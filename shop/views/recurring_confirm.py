"""Publieke bevestigpagina van een vaste bestelling met automatische incasso.

De klant komt hier via de link in de mail. Geen login: het ondertekende token is
het enige bewijs, en het wordt tegen DEZE tenant-host geladen (patroon
``shop/views/invoice_pay.py``). De pagina toont wat hij bevestigt, hij vinkt het
akkoord aan, en dan gaat hij door naar iDEAL.

Alleen HTTP-afhandeling: token laden, Form binden, service aanroepen, renderen.
De logica zit in ``recurring_orders.services.mandate_confirm``.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy, pgettext
from django.views.decorators.http import require_http_methods
from django_ratelimit.decorators import ratelimit

from core.logging import get_logger
from payments.models import DirectDebitMandate
from recurring_orders.services.mandate_confirm import (
    RESULT_OK,
    confirm_mandate_request,
    mandate_promise_text,
)
from recurring_orders.services.mandate_invite import (
    load_mandate_invite,
    load_mandate_return,
)
from recurring_orders.services.mandate_overview import (
    build_mandate_overview,
    first_confirmable_run_date,
    format_date_nl,
)
from shop.forms import MandateConfirmForm
from shop.seo import build_meta_context

logger = get_logger(__name__)

TEMPLATE = "webshop/recurring_confirm.html"
RESULT_TEMPLATE = "webshop/recurring_confirm_result.html"
REDIRECT_TEMPLATE = "webshop/payment_redirect.html"

#: Ruime rem tegen botverkeer; achter een kantoor-NAT delen klanten hun IP.
CONFIRM_RATE = "20/m"
#: De terugkeerpagina vraagt zo nodig de status bij Mollie op, dus ook die krijgt
#: een rem. Ruimer dan de POST: de klant kan hem legitiem verversen.
RETURN_RATE = "30/m"

#: Eén tekst voor "bestaat niet", "verlopen" en "andere bakkerij". Verschillende
#: teksten zouden verklappen welke tokens bestaan. Lui, zodat ze de taal van het verzoek
#: volgen (61T021).
ONGELDIG_TITEL = gettext_lazy("Deze link werkt niet meer")
ONGELDIG_TEKST = gettext_lazy(
    "De link is verlopen of al gebruikt. Vraag de bakkerij om een nieuwe bevestigmail."
)


def _no_store(response: HttpResponse) -> HttpResponse:
    """Nooit uit de cache: deze pagina toont een betaalstatus en een CSRF-token."""
    response["Cache-Control"] = "no-store, no-cache, must-revalidate"
    return response


def _ongeldig(request: HttpRequest, *, titel: str = "", tekst: str = "") -> HttpResponse:
    tenant = request.tenant  # type: ignore[attr-defined]
    meta = build_meta_context(
        request=request, tenant=tenant, title_suffix=_("Vaste bestelling"), noindex=True
    )
    response = render(
        request,
        RESULT_TEMPLATE,
        {
            **meta,
            "tenant": tenant,
            "gelukt": False,
            "titel": titel or ONGELDIG_TITEL,
            "tekst": tekst or ONGELDIG_TEKST,
            "opnieuw_url": "",
        },
        status=404 if not titel else 200,
    )
    return _no_store(response)


def _kaart_context(mandate: DirectDebitMandate) -> dict[str, object]:
    """Wat de klant leest: regels, ritme, afhaalpunt, eerste dag en bedrag."""
    overview = build_mandate_overview(mandate)
    schedule = mandate.schedule
    eerste = first_confirmable_run_date(schedule) if schedule is not None else None
    return {
        "mandate": mandate,
        "regels": [
            {
                "aantal": line.quantity,
                "naam": line.product_name,
                # Als getal: de pagina toont het in de notatie van de taal (61T021).
                "bedrag": line.amount,
            }
            for line in overview.lines
        ],
        "ritme_label": overview.ritme_label,
        "pickup_location_name": overview.pickup_location_name,
        # De neutrale broer: bij afhalen het afhaalpunt, bij bezorgen het adres.
        # De klant tekent hier een machtiging; een leeg vak onder het kopje
        # "Afhalen" is precies wat hij later niet moet kunnen betwisten.
        "locatie_label": overview.locatie_label,
        "locatie_waarde": overview.locatie_waarde,
        "is_bezorging": overview.fulfilment_type == "delivery",
        "period_label": overview.period_label,
        "period_total": overview.total,
        "eerste_afhaaldag": format_date_nl(eerste) if eerste is not None else "",
    }


@require_http_methods(["GET", "POST"])
@ratelimit(key="ip", rate=CONFIRM_RATE, method="POST", block=True)  # type: ignore[untyped-decorator]
def mandate_confirm(request: HttpRequest, token: str) -> HttpResponse:
    """Toon de kaart (GET) of bevestig en start de eerste betaling (POST)."""
    tenant = getattr(request, "tenant", None)
    if tenant is None:
        return _ongeldig(request)

    mandate = load_mandate_invite(token, tenant)
    if mandate is None:
        return _ongeldig(request)

    # Bewust `request.POST` en niet `request.POST or None`: een lege POST is een
    # falsy QueryDict, en dan zou het formulier ongebonden zijn en de klant geen
    # foutmelding zien maar een schone kaart.
    form = MandateConfirmForm(request.POST) if request.method == "POST" else None
    if form is not None and form.is_valid():
        ip = request.META.get("REMOTE_ADDR") or None
        result = confirm_mandate_request(mandate, ip=ip)
        if result.status == RESULT_OK and result.checkout_url:
            return _redirect_page(request, result.checkout_url)
        logger.warning(
            "mandate_confirm_not_started",
            mandate_id=mandate.pk,
            result_status=result.status,
        )
        return _ongeldig(
            request,
            titel=_("Bevestigen lukte niet"),
            tekst=_(
                "Er ging iets mis bij het starten van de betaling. "
                "Probeer het zo nog eens, of neem contact op met de bakkerij."
            ),
        )

    meta = build_meta_context(
        request=request, tenant=tenant, title_suffix=_("Je vaste bestelling"), noindex=True
    )
    response = render(
        request,
        TEMPLATE,
        {
            **meta,
            "tenant": tenant,
            "form": form or MandateConfirmForm(),
            "token": token,
            "akkoord_tekst": mandate_promise_text(tenant),
            **_kaart_context(mandate),
        },
    )
    return _no_store(response)


def _redirect_page(request: HttpRequest, checkout_url: str) -> HttpResponse:
    """Doorstuurpagina op de eigen host naar de Mollie-checkout.

    Geen ``HttpResponseRedirect``: de CSP van de webshop heeft
    ``form-action 'self'`` en browsers passen die toe op de hele redirect-keten
    na een formulier-submit; een 302 naar Mollie wordt dan stil geweigerd
    (gevonden op productie, zie ``shop/views/invoice_pay.py``).
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    meta = build_meta_context(
        request=request,
        tenant=tenant,
        title_suffix=pgettext("paginatitel", "Doorsturen"),
        noindex=True,
    )
    response = render(
        request,
        REDIRECT_TEMPLATE,
        {
            **meta,
            "tenant": tenant,
            "checkout_url": checkout_url,
            "redirect_title": _("Je betaling staat klaar"),
            "redirect_body": _(
                "We sturen je door naar iDEAL. Deze eerste betaling is meteen je machtiging."
            ),
            "redirect_note": "",
        },
    )
    return _no_store(response)


@require_http_methods(["GET"])
@ratelimit(key="ip", rate=RETURN_RATE, method="GET", block=True)  # type: ignore[untyped-decorator]
def mandate_confirm_return(request: HttpRequest, token: str) -> HttpResponse:
    """Terugkeerpagina na iDEAL: gelukt, of nog eens proberen.

    Vraagt de status actief bij Mollie op (zelfde patroon als
    ``shop/views/status.py``), zodat de klant niet op de webhook hoeft te
    wachten. Muteert zelf niets aan het mandaat: dat doet de webhook-afhandeling
    (COMMIT_7).
    """
    tenant = getattr(request, "tenant", None)
    if tenant is None:
        return _ongeldig(request)

    mandate = load_mandate_return(token, tenant)
    if mandate is None:
        return _ongeldig(request)

    betaald = _payment_is_paid(mandate)
    meta = build_meta_context(
        request=request, tenant=tenant, title_suffix=_("Vaste bestelling"), noindex=True
    )
    response = render(
        request,
        RESULT_TEMPLATE,
        {
            **meta,
            "tenant": tenant,
            "gelukt": betaald,
            # In de taal van het verzoek, net als de bevestigpagina (61T023).
            "titel": (
                _("Je vaste bestelling staat") if betaald else _("De betaling is niet gelukt")
            ),
            "tekst": (
                _(
                    "Je hoeft verder niets te doen. Je bestelling staat voortaan klaar en het "
                    "bedrag wordt automatisch afgeschreven."
                )
                if betaald
                else _("Er is niets afgeschreven. Probeer het gerust nog een keer.")
            ),
            "opnieuw_url": "",
        },
    )
    return _no_store(response)


def _payment_is_paid(mandate: DirectDebitMandate) -> bool:
    """Is de eerste betaling betaald? Vraagt zo nodig één keer bij Mollie na."""
    payment = mandate.first_payment
    if payment is None:
        return False
    if payment.status == "paid":
        return True
    if payment.status in ("failed", "cancelled", "expired") or not payment.mollie_payment_id:
        return False

    from payments.services import PaymentService

    try:
        service = PaymentService(tenant=mandate.tenant)
        updated = service.process_webhook(payment.mollie_payment_id)
    except Exception:  # noqa: BLE001 - status onbekend = nog niet betaald tonen
        logger.warning("mandate_return_status_check_failed", mandate_id=mandate.pk, exc_info=True)
        return False
    return bool(updated.status == "paid")

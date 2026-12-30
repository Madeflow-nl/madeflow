"""Reserveer direct op de bestelsite: gegevens, betalen en de terugkeer na Mollie.

Alleen HTTP: gate, formulier, service, redirect of pagina. Vastleggen en de
regels staan in ``production/services/reserveer_vandaag.py``. Zie
``docs/features/reserveer-direct.md``.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from django.http import Http404, HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_http_methods
from django_ratelimit.decorators import ratelimit

from api.turnstile import verify_turnstile
from core.logging import get_logger
from core.models import Tenant
from orders.models import Order
from payments.models import Payment
from payments.services import PaymentService
from production.forms_reserveer import KeuzeForm, ReserveerForm
from production.services.reserveer_vandaag import (
    BetalingNietGestart,
    BetalingWordtGestart,
    Klant,
    NetVerkocht,
    NietOnlineTeReserveren,
    ReserverenNietMogelijk,
    reserveer_vandaag,
    samenvatting,
    uitkomst_voor_klant,
)
from production.services.vandaag_te_koop import vandaag_te_koop
from shop.seo import build_meta_context

logger = get_logger(__name__)
TEMPLATE = "webshop/reserveer.html"


def _tenant(request: HttpRequest) -> Tenant:
    tenant: Tenant | None = getattr(request, "tenant", None)
    if tenant is None or not (tenant.vandaag_reserveren and tenant.vandaag_te_koop_publiek):
        raise Http404
    return tenant


def _context(
    request: HttpRequest, tenant: Tenant, keuze: dict[int, int], **extra: Any
) -> dict[str, Any]:
    regels = samenvatting(tenant, keuze)
    meta = build_meta_context(
        request=request, tenant=tenant, title_suffix="Reserveer direct", noindex=True
    )
    return {
        **meta,
        "regels": regels,
        "totaal": sum((r.prijs * r.aantal for r in regels), Decimal("0")),
        "stuks": sum(r.aantal for r in regels),
        "keuze_tekst": ",".join(f"{r.product_id}:{r.aantal}" for r in regels),
        # Klanten moeten zien dat dit voor vandaag is (productowner 19 nov 2026): datum en sluittijd.
        "ophaaldag": timezone.localdate(),
        "sluit_om": vandaag_te_koop(tenant).get("sluit_om"),
        **extra,
    }


@require_http_methods(["GET", "POST"])
@ratelimit(key="ip", rate="10/m", method="POST", block=True)  # type: ignore[untyped-decorator]
def reserveer(request: HttpRequest) -> HttpResponse:
    """GET: samenvatting en gegevens (frame B). POST: vastleggen en naar Mollie."""
    tenant = _tenant(request)
    if request.method == "GET":
        keuze = KeuzeForm(request.GET).keuze_of_leeg()
        form = ReserveerForm(initial={"sleutel": uuid.uuid4()})
        return render(request, TEMPLATE, _context(request, tenant, keuze, form=form))

    form = ReserveerForm(request.POST)
    if form.is_bot():
        return render(request, TEMPLATE, _context(request, tenant, {}, form=ReserveerForm()))
    if not form.is_valid():
        keuze = KeuzeForm(request.POST).keuze_of_leeg()
        return render(request, TEMPLATE, _context(request, tenant, keuze, form=form), status=400)
    data = form.cleaned_data
    if not verify_turnstile(data.get("turnstile_token")):
        # Zelfde botcontrole als de webshopcheckout: één aanvraag houdt anders brood vast.
        return render(
            request,
            TEMPLATE,
            _context(request, tenant, data["keuze"], form=form, botcontrole=True),
            status=403,
        )
    try:
        resultaat = reserveer_vandaag(
            tenant,
            data["keuze"],
            Klant(naam=data["naam"], email=data["email"], telefoon=data["telefoon"]),
            idempotency_key=str(data["sleutel"]),
            terug_url=lambda token: request.build_absolute_uri(
                reverse("shop-reserveer-terug", kwargs={"tracking_token": token})
            ),
            webhook_url=request.build_absolute_uri("/api/payments/webhook/"),
        )
    except NetVerkocht:
        return render(request, TEMPLATE, _context(request, tenant, {}, net_verkocht=True))
    except ReserverenNietMogelijk:
        return render(request, TEMPLATE, _context(request, tenant, {}, dicht=True))
    except NietOnlineTeReserveren:
        return render(request, TEMPLATE, _context(request, tenant, {}, niet_online=True))
    except BetalingWordtGestart:
        return render(
            request, TEMPLATE, _context(request, tenant, data["keuze"], form=form, even_geduld=True)
        )
    except BetalingNietGestart:
        # Nieuwe sleutel: opnieuw proberen is een nieuwe poging, geen herhaling van de mislukte.
        opnieuw = request.POST.copy()
        opnieuw["sleutel"] = str(uuid.uuid4())
        return render(
            request,
            TEMPLATE,
            _context(request, tenant, data["keuze"], form=ReserveerForm(opnieuw), betaalfout=True),
        )
    # Geen 302: de CSP heeft form-action 'self' en browsers weigeren dan stil een redirect
    # naar Mollie na een formulier (gezien op de feature-server, 15 nov 2026; zelfde val als
    # de factuurpagina op 26 jul). De gedeelde doorstuurpagina gebruikt een meta-refresh.
    return render(
        request,
        "webshop/payment_redirect.html",
        {
            **build_meta_context(
                request=request, tenant=tenant, title_suffix="Reserveer direct", noindex=True
            ),
            "tenant": tenant,
            "checkout_url": resultaat.checkout_url,
            "redirect_title": _("Je betaling staat klaar"),
            "redirect_body": _("We sturen je door om bestelling %(nummer)s te betalen.")
            % {"nummer": resultaat.order.order_number},
        },
    )


def _order(request: HttpRequest, tracking_token: str) -> Order:
    tenant = _tenant(request)
    order = Order.get_by_tracking_token(tracking_token, tenant=tenant)
    if order is None or getattr(order, "online_reservering", None) is None:
        raise Http404
    return order


@require_GET
def reserveer_terug(request: HttpRequest, tracking_token: str) -> HttpResponse:
    """Terug van Mollie (frame C): de uitkomst, of 'we checken je betaling' tot die er is."""
    order = _order(request, tracking_token)
    if uitkomst_voor_klant(order) == "wachten":
        _vraag_mollie(order)
        order.refresh_from_db()
    meta = build_meta_context(
        request=request, tenant=order.tenant, title_suffix="Reserveer direct", noindex=True
    )
    return render(
        request,
        "webshop/reserveer_terug.html",
        {
            **meta,
            "uitkomst": uitkomst_voor_klant(order),
            "order": order,
            "status_url": reverse(
                "shop-reserveer-status", kwargs={"tracking_token": tracking_token}
            ),
        },
    )


@require_GET
@ratelimit(key="ip", rate="60/m", method="GET", block=True)  # type: ignore[untyped-decorator]
def reserveer_status(request: HttpRequest, tracking_token: str) -> JsonResponse:
    """Alleen de uitkomst, voor de terugkeerpagina die wacht op de webhook."""
    order = _order(request, tracking_token)
    response = JsonResponse({"uitkomst": uitkomst_voor_klant(order)})
    response["Cache-Control"] = "no-store"
    return response


def _vraag_mollie(order: Order) -> None:
    """Webhook nog niet binnen: één keer zelf bij Mollie kijken (zoals payment_return)."""
    payment = Payment.objects.filter(order=order).order_by("-created_at").first()
    if payment is None or not payment.mollie_payment_id:
        return
    try:
        PaymentService(tenant=order.tenant).process_webhook(payment.mollie_payment_id)
    except Exception:  # noqa: BLE001 - de pagina wacht dan gewoon op de webhook
        logger.warning("reserveer_mollie_status_check_failed", exc_info=True, order_id=order.pk)

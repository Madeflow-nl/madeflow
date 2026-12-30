"""Publieke betaalpagina per factuur (PLAN_BITCOIN_FACTUUR_BETALING COMMIT_5).

Een stabiele URL die de bakker in de mail, op de PDF en in de backoffice kan
delen: hij verwijst nergens naar een gepinde koers. De BTCPay-invoice ontstaat
pas bij de klik, want die vervalt na ~15 minuten.

Alleen HTTP-afhandeling: token-lookup mét tenant (host-match, patroon
``shop/views/status.py``), form-binding, service-aanroep, render. De
betaal-logica zit in ``payments.services_btcpay``.
"""

from __future__ import annotations

from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils import translation
from django.utils.translation import gettext as _
from django.utils.translation import pgettext
from django.views.decorators.http import require_http_methods
from django_ratelimit.core import is_ratelimited
from django_ratelimit.decorators import ratelimit

from core.logging import get_logger
from orders.models import Invoice
from orders.services.invoice_pay_page import build_invoice_pay_url
from payments.services_btcpay import BtcpayError, BtcpayService
from pricing.services import bitcoin_gate_open
from shop.forms import InvoicePayFocusForm, InvoicePayMethodForm
from shop.seo import build_meta_context

logger = get_logger(__name__)

TEMPLATE = "webshop/invoice_pay.html"
#: Gedeeld met de "opnieuw betalen"-knop van de webshop (shop/views/status.py).
REDIRECT_TEMPLATE = "webshop/payment_redirect.html"


def _get_invoice(request: HttpRequest, pay_token: str) -> Invoice:
    """Zoek de factuur bij dit token op DEZE tenant-host, of 404.

    De tenant-match is de hele beveiliging tegen cross-tenant-toegang: een token
    van bakker A op de host van bakker B bestaat niet.
    """
    invoice: Invoice | None = Invoice.objects.filter(
        tenant=request.tenant,  # type: ignore[attr-defined]
        pay_token=pay_token,
        is_credit_note=False,
    ).first()
    if invoice is None:
        raise Http404("Onbekende betaallink.")
    return invoice


def _available_methods(invoice: Invoice) -> list[str]:
    """Betaalmethodes die voor deze factuur nu echt open staan (fail-closed)."""
    if invoice.is_paid:
        return []
    methods = []
    if invoice.payment_link_url:
        methods.append("mollie")
    if bitcoin_gate_open(invoice.tenant):
        methods.append("bitcoin")
    return methods


#: Ruime rem op de pagina zelf, tegen botverkeer. Bewust hoger dan de oude 10/m:
#: die getalswaarde hoorde bij de BTCPay-tak, en sinds ook de Mollie-knop post
#: (zie de docstring hieronder) zouden gratis kliks het budget van de dure tak
#: opeten. Achter een kantoor-NAT delen bovendien alle klanten een IP.
PAGE_RATE = "30/m"
#: Strakke rem op de enige tak die een externe call doet.
BITCOIN_RATE = "10/m"


@require_http_methods(["GET", "POST"])
@ratelimit(key="ip", rate=PAGE_RATE, method="POST", block=True)  # type: ignore[untyped-decorator]
def invoice_pay(request: HttpRequest, pay_token: str) -> HttpResponse:
    """Toon de betaalpagina (GET) of start een betaling (POST).

    Beide knoppen posten hierheen, ook Mollie, waarvan de bestemming allang in
    de database staat. Dat is bewust: `methods` wordt bij elke POST opnieuw uit
    de verse factuur bepaald, dus een tabblad dat sinds gisteren openstaat kan
    geen tweede betaling meer starten op een factuur die inmiddels betaald is.
    Een `<a href>` besliste dat bij het laden van de pagina, en dat oordeel
    veroudert stil.
    """
    invoice = _get_invoice(request, pay_token)
    # Eigen tussenpagina in de factuurtaal (COMMIT_81): Mollie lokaliseert payment links
    # niet, dus deze pagina en de doorstuurpagina volgen de documentcontext. `override`
    # zet de taal na afloop altijd terug, ook bij een fout.
    with translation.override(invoice.language):
        return _invoice_pay(request, invoice)


def _invoice_pay(request: HttpRequest, invoice: Invoice) -> HttpResponse:
    """GET toont de pagina, POST start de betaling; altijd binnen de factuurtaal."""
    methods = _available_methods(invoice)
    error = ""

    if request.method == "POST":
        checkout_url, method, error = _start_payment(request, invoice, methods)
        if checkout_url:
            return _redirect_page(request, invoice, checkout_url, method)

    tenant = request.tenant  # type: ignore[attr-defined]
    meta = build_meta_context(
        request=request,
        tenant=tenant,
        title_suffix=pgettext("paginatitel", "Betalen"),
        noindex=True,
    )
    getoond, andere_methode = _focus_methods(request, methods)
    response = render(
        request,
        TEMPLATE,
        {
            **meta,
            "tenant": tenant,
            "invoice": invoice,
            "mollie_available": "mollie" in getoond,
            "bitcoin_available": "bitcoin" in getoond,
            "andere_methode": andere_methode,
            "payment_error": error,
        },
    )
    # Nooit uit de cache serveren (zelfde reden als shop/views/status.py). Deze
    # pagina toont een betaalstatus en draagt een CSRF-token: een herleefde
    # kopie uit de browsercache laat een betaalde factuur er onbetaald uitzien
    # en post met een token dat inmiddels verlopen kan zijn.
    response["Cache-Control"] = "no-store, no-cache, must-revalidate"
    return response


#: ``?methode=`` uit de QR-code op de factuur-PDF -> interne methodenaam.
_METHODE_PARAM = {"ideal": "mollie", "bitcoin": "bitcoin"}


def _focus_methods(request: HttpRequest, methods: list[str]) -> tuple[list[str], bool]:
    """Welke knoppen de pagina toont, en of er een andere methode achter zit.

    Elke QR op de factuur-PDF opent deze pagina met ``?methode=ideal`` of
    ``?methode=bitcoin``: de klant scande al voor die route, dus alleen die knop.
    Alleen weergave; een POST kiest nog steeds uit de verse ``methods``. Een
    onbekende of niet (meer) beschikbare methode toont gewoon alles.
    """
    form = InvoicePayFocusForm(request.GET)
    if not form.is_valid():
        return methods, False
    gekozen = _METHODE_PARAM[form.cleaned_data["methode"]]
    if gekozen not in methods:
        return methods, False
    return [gekozen], len(methods) > 1


def _redirect_page(
    request: HttpRequest, invoice: Invoice, checkout_url: str, method: str
) -> HttpResponse:
    """Doorstuurpagina op de eigen host naar de externe checkout.

    GEEN ``HttpResponseRedirect``: de CSP van de webshop heeft
    ``form-action 'self'``, en browsers passen die directive toe op de hele
    redirect-keten na een formulier-submit. Een 302 naar de BTCPay- of
    Mollie-host wordt dan STIL geweigerd; de klant ziet dan een pagina die
    niets doet (gevonden op productie, 26 jul 2026). Een meta-refresh en een
    gewone link vallen niet onder ``form-action`` en werken dus wel, ook zonder
    JavaScript.
    """
    is_bitcoin = method == "bitcoin"
    tenant = request.tenant  # type: ignore[attr-defined]
    meta = build_meta_context(
        request=request,
        tenant=tenant,
        title_suffix=pgettext("paginatitel", "Doorsturen"),
        noindex=True,
    )
    return render(
        request,
        REDIRECT_TEMPLATE,
        {
            **meta,
            "tenant": tenant,
            "checkout_url": checkout_url,
            "redirect_title": (
                _("Je Bitcoin-betaling staat klaar") if is_bitcoin else _("Je betaling staat klaar")
            ),
            "redirect_body": _("We sturen je door naar de betaalpagina voor factuur %(nummer)s.")
            % {"nummer": invoice.invoice_number},
            "redirect_note": (
                _(
                    "De koers staat ongeveer 15 minuten vast. Lukt het niet op tijd, "
                    "begin dan gewoon opnieuw."
                )
                if is_bitcoin
                else ""
            ),
        },
    )


def _start_payment(
    request: HttpRequest, invoice: Invoice, methods: list[str]
) -> tuple[str, str, str]:
    """Bepaal waar de klant heen moet; geeft (checkout-URL, methode, foutmelding).

    Waarheids-contract: geeft alleen een URL terug voor een methode die op DIT
    moment openstaat voor DEZE factuur, en anders een lege URL met een
    verklarende tekst. Nooit beide gevuld.

    Twee lagen (ADR-0002): de voordeur accepteert alleen een methode uit
    ``methods`` (vers uit de database bepaald), en ``create_invoice_for_invoice``
    weigert daarnaast zelf een creditnota of een bedrag van EUR 0.

    Mollie kost hier geen externe call: die betaallink staat al opgeslagen. De
    POST is er puur om de vraag "mag dit nog?" op het moment van klikken te
    stellen in plaats van bij het laden van de pagina.
    """
    form = InvoicePayMethodForm(request.POST, available_methods=methods)
    if not form.is_valid():
        # Een inmiddels betaalde factuur landt hier ook, maar krijgt geen
        # foutmelding: de template toont dan zijn eigen "deze factuur is
        # betaald"-blok, en dat is de betere boodschap. Deze tekst is voor een
        # methode die niet (meer) openstaat op een factuur die nog openstaat.
        return "", "", _("Deze betaalmethode is nu niet beschikbaar. Ververs de pagina.")

    method = str(form.cleaned_data["method"])
    if method == "mollie":
        return invoice.payment_link_url, method, ""

    # Eigen rem op de tak die de BTCPay-node aanspreekt, los van de pagina-rem
    # hierboven. Geen `block=True`: de klant blijft op zijn eigen betaalpagina
    # met een leesbare melding, in plaats van op een kale 403 van de webserver.
    if is_ratelimited(
        request,
        group="invoice_pay_bitcoin",
        key="ip",
        rate=BITCOIN_RATE,
        method=("POST",),
        increment=True,
    ):
        logger.warning(
            "invoice_pay_bitcoin_ratelimited",
            invoice_number=invoice.invoice_number,
            tenant=invoice.tenant_id,
        )
        return (
            "",
            "",
            _("Je hebt dit net al een paar keer geprobeerd. Wacht even en probeer opnieuw."),
        )

    try:
        _betaling, checkout_url = BtcpayService(invoice.tenant).create_invoice_for_invoice(
            invoice, redirect_url=build_invoice_pay_url(invoice)
        )
    except (BtcpayError, ValueError) as exc:
        logger.warning(
            "invoice_pay_bitcoin_failed",
            invoice_number=invoice.invoice_number,
            tenant=invoice.tenant_id,
            error=str(exc),
        )
        return "", "", _("Bitcoin-betalen lukt nu even niet. Probeer het later opnieuw.")
    return checkout_url, method, ""

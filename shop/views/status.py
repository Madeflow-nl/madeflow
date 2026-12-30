from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.core.exceptions import ImproperlyConfigured
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone as tz
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST
from django_ratelimit.core import is_ratelimited
from django_ratelimit.decorators import ratelimit

from accounts.models import CustomerAccount
from branding.models import BrandKit
from branding.services import effective_thanks_media
from core.logging import get_logger
from orders.models import Order
from orders.services.open_order import datum_voorbij
from payments.models import Payment
from payments.services import PaymentService
from payments.services_btcpay import BtcpayError, BtcpayService
from payments.services_modification import retry_charge_amount
from promotions.services.readside import promo_discount_summary
from shop.forms import OrderRetryMethodForm
from shop.seo import build_meta_context
from shop.services.confirmation_recurring import build_confirmation_recurring_context

logger = get_logger(__name__)


def payment_return(request: HttpRequest, tracking_token: str) -> HttpResponse:
    """
    Handle customer return from Mollie checkout.

    Checks payment status and redirects to appropriate page:
    - paid -> confirmation page
    - failed/canceled/expired -> payment failed page
    - pending -> show waiting page with auto-refresh
    """
    order = Order.get_by_tracking_token(tracking_token, tenant=request.tenant)  # type: ignore[attr-defined]
    if not order:
        return render(request, "webshop/order_not_found.html", status=404)

    # Get latest payment for this order
    payment = Payment.objects.filter(order=order).order_by("-created_at").first()

    if not payment:
        # No payment found, redirect to failed page. Beslispunt-log: order zonder
        # payment-record wordt als mislukt behandeld (order_id, geen token = PII).
        logger.info("payment_return_no_payment_record", order_id=order.id)
        return redirect("shop-payment-failed", tracking_token=tracking_token)

    # Check payment status
    if payment.status == "paid":
        return redirect("shop-confirmation", tracking_token=tracking_token)

    if payment.status in ("failed", "cancelled", "expired"):
        return redirect("shop-payment-failed", tracking_token=tracking_token)

    # Status is pending/open - check with Mollie directly
    try:
        if not payment.mollie_payment_id:
            return redirect("shop-payment-failed", tracking_token=tracking_token)
        service = PaymentService(tenant=order.tenant)
        updated_payment = service.process_webhook(payment.mollie_payment_id)
        if updated_payment.status == "paid":
            return redirect("shop-confirmation", tracking_token=tracking_token)
        if updated_payment.status in ("failed", "cancelled", "expired"):
            return redirect("shop-payment-failed", tracking_token=tracking_token)
    except Exception:
        # order_id, geen token: het volgtoken verloopt nooit (koude blik 22 okt).
        logger.warning(
            "mollie_status_check_failed",
            exc_info=True,
            order_id=order.id,
        )

    # Still pending/open - customer abandoned payment
    tenant = request.tenant  # type: ignore[attr-defined]
    meta = build_meta_context(
        request=request,
        tenant=tenant,
        title_suffix="Betaling",
        noindex=True,
    )
    return render(
        request,
        "webshop/payment_abandoned.html",
        {
            **meta,
            "order": order,
            "tracking_token": tracking_token,
            **_retry_context(order),
            "datum_voorbij": datum_voorbij(order),
        },
    )


def confirmation(request: HttpRequest, tracking_token: str) -> HttpResponse:
    """Order confirmation page after successful payment."""
    order = Order.get_by_tracking_token(tracking_token, tenant=request.tenant)  # type: ignore[attr-defined]
    if not order:
        return render(request, "webshop/order_not_found.html", status=404)

    from recurring_orders.services.checkout_activation import (
        accepted_without_provider_settle,
        handle_checkout_intent_outcome,
    )

    # COD, on_account, demo- en nulorders krijgen geen latere providerwebhook.
    # De normale redirect naar deze pagina is daarom naast idempotency-replay
    # het herstelpad voor een tijdelijk mislukte schedule-activatie.
    if accepted_without_provider_settle(order):
        handle_checkout_intent_outcome(order.pk, "paid")

    tenant = request.tenant  # type: ignore[attr-defined]
    meta = build_meta_context(
        request=request,
        tenant=tenant,
        title_suffix="Bevestiging",
        noindex=True,
    )
    lines = order.lines.select_related("product").all()

    # Build reorder items for "Bestel opnieuw" button via canonieke service.
    from shop.services.reorder import build_cart_items_from_order

    reorder_items, reorder_skipped_count = build_cart_items_from_order(order)

    # Derive first name for greeting
    full_name = order.billing_name or (order.customer.name if order.customer else "")
    first_name = full_name.split()[0] if full_name else ""

    # Filter out shipping fee lines for the product list
    # (een vrije regel is geen verzendregel en blijft dus staan)
    display_lines = [ln for ln in lines if not (ln.product and ln.product.is_shipping_fee)]
    # Recepten (digitale producten) komen per mail; de pagina zegt dat (geen extra query).
    heeft_recepten = any(ln.product and ln.product.is_digitaal for ln in display_lines)

    # Account block context
    has_account = False
    if order.customer_id:
        has_account = CustomerAccount.objects.filter(
            customer=order.customer, tenant=tenant, is_active=True
        ).exists()
    account_email = order.billing_email or ""
    create_account_url = reverse(
        "create_consumer_account", kwargs={"tracking_token": tracking_token}
    )
    from notifications.context._helpers import _get_cutoff_parts

    cutoff = _get_cutoff_parts(order, tenant)

    # Bedank-filmpje (herbruikt de tenant-gescoopte media-keten van de QR-bedankpagina).
    # Op de webshop vervangt alléén een echt geüpload thanks_video het vinkje; de welkom-foto
    # (die in de keten als terugval-image meekomt) doet dat hier NIET -> vinkje blijft.
    media = effective_thanks_media(tenant)
    has_thanks_video = bool(BrandKit.load(tenant).thanks_video)
    try:
        from accounts.utils import get_customer_account

        recurring_context = build_confirmation_recurring_context(
            tenant=tenant,
            order=order,
            account=get_customer_account(request),
            create_account_url=create_account_url,
        )
    except Exception:
        logger.warning(
            "confirmation_recurring_context_failed",
            exc_info=True,
            order_id=order.id,
        )
        recurring_context = {"confirmation_recurring_show": False}

    return render(
        request,
        "webshop/confirmation.html",
        {
            **meta,
            "order": order,
            "order_number": order.order_number,
            "lines": display_lines,
            "heeft_recepten": heeft_recepten,
            "promo_discount": promo_discount_summary(order),
            "first_name": first_name,
            "reorder_items": reorder_items,
            "reorder_skipped_count": reorder_skipped_count,
            "bakery_phone": tenant.company_phone or "",
            "bakery_email": tenant.notification_email or "",
            "has_account": has_account,
            "account_email": account_email,
            "create_account_url": create_account_url,
            "cutoff": cutoff,
            "thanks_video_url": media.video_url,
            "thanks_image_url": media.image_url if has_thanks_video else "",
            "thanks_poster_url": media.poster_url,
            **recurring_context,
        },
    )


def payment_failed(request: HttpRequest, tracking_token: str) -> HttpResponse:
    """Pagina waar de klant zijn bestelling alsnog kan betalen.

    Heet "payment_failed" omdat Mollie hier bij een mislukte betaling op
    terugkomt, maar het is ook de bestemming van de herinneringsmails. Die gaan
    naar bestellingen waar NOOIT een betaling voor is gestart, dus de pagina
    mag niet blind "je betaling is afgewezen" zeggen: dan leest de klant een
    onwaarheid over zijn eigen bestelling.
    """
    order = Order.get_by_tracking_token(tracking_token, tenant=request.tenant)  # type: ignore[attr-defined]
    if not order:
        return render(request, "webshop/order_not_found.html", status=404)

    # Niets meer te betalen? Dan hoort de klant op de bevestiging, niet op een
    # pagina over een betaling. Zelfde grens als payment_retry hieronder, zodat
    # de pagina en de knop niet uit elkaar kunnen lopen.
    if order.status not in ("pending", "failed"):
        return redirect("shop-confirmation", tracking_token=tracking_token)

    payment = Payment.objects.filter(order=order).order_by("-created_at").first()
    nooit_betaald = payment is None

    tenant = request.tenant  # type: ignore[attr-defined]
    meta = build_meta_context(
        request=request,
        tenant=tenant,
        title_suffix=_("Bestelling afronden") if nooit_betaald else _("Betaling mislukt"),
        noindex=True,
    )

    return render(
        request,
        "webshop/payment_failed.html",
        {
            **meta,
            "order": order,
            "order_number": order.order_number,
            "payment_status": payment.status if payment else "unknown",
            "nooit_betaald": nooit_betaald,
            "tracking_token": tracking_token,
            **_retry_context(order),
            "datum_voorbij": datum_voorbij(order),
        },
    )


def order_status(request: HttpRequest, tracking_token: str) -> HttpResponse:
    """Public order status page."""
    order = Order.get_by_tracking_token(tracking_token, tenant=request.tenant)  # type: ignore[attr-defined]

    if not order:
        return render(request, "webshop/order_not_found.html", status=404)

    tenant = request.tenant  # type: ignore[attr-defined]
    meta = build_meta_context(
        request=request,
        tenant=tenant,
        title_suffix="Bestelstatus",
        noindex=True,
    )

    # Account-prompt context (COMMIT_19): alleen tonen voor guests met een customer.
    has_account = False
    create_account_url = ""
    account_email = ""
    cutoff: dict[str, Any] | None = None
    if order.customer_id and not request.user.is_authenticated:
        has_account = CustomerAccount.objects.filter(
            customer=order.customer, tenant=tenant, is_active=True
        ).exists()
        account_email = order.billing_email or ""
        create_account_url = reverse(
            "create_consumer_account", kwargs={"tracking_token": tracking_token}
        )
        from notifications.context._helpers import _get_cutoff_parts

        cutoff = _get_cutoff_parts(order, tenant)

    # Owner-knop: elke ingelogde klant met een actief account voor deze customer
    # + tenant ziet de Bekijken/wijzigen-knop. Sluit aan op order_edit-view die
    # zelf ook deze check doet (anders 404). `allows_on_account` is een B2B-
    # betaalmethode-flag en NIET vereist voor self-service-edit.
    is_owner = False
    if request.user.is_authenticated and order.customer_id:
        is_owner = CustomerAccount.objects.filter(
            user=request.user,
            customer=order.customer,
            tenant=tenant,
            is_active=True,
        ).exists()

    response = render(
        request,
        "webshop/order_status.html",
        {
            **meta,
            "tracking_token": tracking_token,
            "order_number": order.order_number,
            "has_account": has_account,
            "account_email": account_email,
            "create_account_url": create_account_url,
            "cutoff": cutoff,
            "is_owner": is_owner,
            "order_id": order.id,
        },
    )
    response["Cache-Control"] = "no-store, no-cache, must-revalidate"
    return response


#: Eigen rem op de tak die de BTCPay-node aanspreekt, los van de pagina-rem: een
#: iDEAL-klik kost ons niets, een bitcoin-klik maakt een invoice op de node.
_RETRY_BITCOIN_RATE = "10/m"


def _retry_methods(order: Order, requires_bitcoin: bool | None = None) -> list[str]:
    """Welke betaalmethodes staan NU open voor deze bestelling.

    Vers uit de database plus de gates (bitcoin heeft een drievoudige poort), niet
    uit wat de klant eerder koos. Altijd minstens Mollie, zodat er nooit een
    bestelling ontstaat die helemaal niet meer te betalen is; behalve bij een
    sats-korting, die alleen met bitcoin betaald mag worden (docs/features/actiecodes.md).
    """
    from pricing.services import get_effective_payment_methods
    from promotions.services.policy import order_requires_bitcoin

    category = getattr(order.customer, "price_category", None)
    methods = get_effective_payment_methods(order.tenant, category) if category else []
    open_methods = [m for m in methods if m in ("mollie", "bitcoin")]
    if requires_bitcoin is None:
        requires_bitcoin = order_requires_bitcoin(order)
    if requires_bitcoin:
        # Sats-korting: alleen bitcoin, nooit de Mollie-terugval (fail-closed). Een lege
        # lijst betekent "nu niet te betalen"; de pagina legt dat uit.
        return [m for m in open_methods if m == "bitcoin"]
    return open_methods or ["mollie"]


def _retry_context(order: Order) -> dict[str, Any]:
    """Welke betaalknoppen de mislukt-/afgebroken-pagina toont.

    ``alleen_bitcoin`` = Mollie staat niet open (sats-korting, of een prijscategorie zonder
    Mollie); ``bitcoin_korting`` = de reden is echt een sats-korting. Alleen dan noemt de pagina
    de korting (koude blik 17 nov).
    """
    from promotions.services.policy import order_requires_bitcoin

    requires_bitcoin = order_requires_bitcoin(order)
    methods = _retry_methods(order, requires_bitcoin)
    return {
        "bitcoin_available": "bitcoin" in methods,
        "alleen_bitcoin": "mollie" not in methods,
        "bitcoin_korting": requires_bitcoin,
    }


def _retry_nothing_left(request: HttpRequest, order: Order, tracking_token: str) -> HttpResponse:
    """De betaalde bijbetalingen dekken het totaal al: geen betaling, wel de bakker erbij.

    Zeldzaam (bv. een bijbetaling waarvan de wijziging niet doorging). De klant krijgt
    geen "betaling mislukt"-tekst, want hij betaalde juist; de bakker krijgt de alert
    "Betaling ontvangen zonder actieve bestelling" en beslist.
    """
    from alerts.services import AlertService
    from payments.services_modification import paid_modification_total

    logger.error("payment_retry_nothing_left", order_id=order.id)
    AlertService.create_payment_without_activation_alert(
        order, amount=paid_modification_total(order)
    )
    return render(
        request,
        "webshop/payment_failed.html",
        {
            "tracking_token": tracking_token,
            "order_number": order.order_number,
            "payment_error": _(
                "Op deze bestelling staat al genoeg betaald. De bakker kijkt ernaar "
                "en neemt contact met je op."
            ),
            "bitcoin_available": False,
            "al_betaald": True,
        },
        status=409,
    )


def _retry_via_bitcoin(
    request: HttpRequest, order: Order, redirect_url: str, amount: Decimal | None = None
) -> str:
    """Start een BTCPay-betaling voor deze order; lege string bij een fout.

    Eigen rem, want deze tak spreekt de node aan. Geen ``block=True``: de klant
    blijft op zijn eigen pagina met een leesbare melding in plaats van een kale
    403 van de webserver.
    """
    if is_ratelimited(
        request,
        group="order_retry_bitcoin",
        key="ip",
        rate=_RETRY_BITCOIN_RATE,
        method=("POST",),
        increment=True,
    ):
        logger.warning("order_retry_bitcoin_ratelimited", order_id=order.id)
        return ""
    try:
        _payment, checkout_url = BtcpayService(order.tenant).create_invoice(
            order, redirect_url=redirect_url, amount=amount
        )
    except (BtcpayError, ImproperlyConfigured, ValueError) as exc:
        logger.error("order_retry_bitcoin_failed", order_id=order.id, error=str(exc))
        return ""
    return str(checkout_url)


@require_POST
@ratelimit(key="ip", rate="5/m", method="POST", block=True)  # type: ignore[untyped-decorator]
def payment_retry(request: HttpRequest, tracking_token: str) -> HttpResponse:
    """Start een nieuwe betaling voor een bestaande, nog onbetaalde bestelling.

    Gebruikt als de eerste poging mislukte of werd afgebroken. Maakt ALTIJD een
    nieuwe betaling, hergebruikt nooit een oude.

    De klant kiest zelf de methode uit wat op dit moment openstaat: koos hij
    eerder bitcoin en strandde dat, dan kan hij nu iDEAL nemen, en andersom.
    De keuzes worden vers uit de database bepaald bij de klik, niet bij het laden
    van de pagina; een tabblad van gisteren kan dus geen bitcoin starten als de
    node intussen plat ligt. Fail-closed via het Form (ADR-0002).
    """
    order = Order.get_by_tracking_token(tracking_token, tenant=request.tenant)  # type: ignore[attr-defined]
    if not order:
        return render(request, "webshop/order_not_found.html", status=404)

    # Eerste bestelling van een machtiging: geen retry hier. Deze pagina maakt
    # een losse betaling (oneoff) en dan komt er nooit een machtiging uit; de
    # klant hoort de bevestiglink opnieuw te gebruiken.
    from payments.services_direct_debit import is_mandate_first_order

    if is_mandate_first_order(order):
        logger.info("payment_retry_refused_mandate_order", order_id=order.id)
        return redirect("shop-confirmation", tracking_token=tracking_token)

    # Alleen retry als order pending/failed is
    if order.status not in ("pending", "failed"):
        # Beslispunt-log: retry geweigerd omdat de order al een andere status heeft.
        logger.info("payment_retry_refused", order_id=order.id, status=order.status)
        return redirect("shop-confirmation", tracking_token=tracking_token)

    # Afhaal- of bezorgdag voorbij (docs/features/checkout-post.md, punt 5): geen
    # betaling meer starten. De mislukt-pagina legt uit waarom.
    if datum_voorbij(order):
        logger.info("payment_retry_refused_datum_voorbij", order_id=order.id)
        return redirect("shop-payment-failed", tracking_token=tracking_token)

    methods = _retry_methods(order)
    form = OrderRetryMethodForm(request.POST, available_methods=methods)
    # Zonder methode valt de POST terug op Mollie; ook die terugval moet openstaan.
    if not form.is_valid() or str(form.cleaned_data.get("method") or "mollie") not in methods:
        logger.info("payment_retry_method_refused", order_id=order.id)
        return render(
            request,
            "webshop/payment_failed.html",
            {
                "tracking_token": tracking_token,
                "order_number": order.order_number,
                "payment_error": _("Deze betaalmethode is nu niet beschikbaar. Ververs de pagina."),
                **_retry_context(order),
            },
            status=400,
        )

    redirect_url = request.build_absolute_uri(
        reverse("shop-payment-return", kwargs={"tracking_token": tracking_token})
    )

    # Een al betaalde bijbetaling gaat van het totaal af (anders betaalt de klant dubbel).
    amount = retry_charge_amount(order)
    if amount is not None and amount <= 0:
        return _retry_nothing_left(request, order, tracking_token)
    if str(form.cleaned_data.get("method") or "mollie") == "bitcoin":
        checkout_url = _retry_via_bitcoin(request, order, redirect_url, amount)
    else:
        webhook_url = request.build_absolute_uri("/api/payments/webhook/")
        service = PaymentService(tenant=order.tenant)
        _payment, checkout_url = service.create_payment(
            order=order,
            redirect_url=redirect_url,
            webhook_url=webhook_url,
            amount=amount,
        )

    if not checkout_url:
        # Fail-closed: zonder checkout-URL zou de doorstuurpagina een knop tonen
        # die nergens heen gaat, met een 200 en zonder spoor. Liever luid falen,
        # zoals de oude redirect(None) deed. Zelfde guard als invoice_pay.
        logger.error("payment_retry_no_checkout_url", order_id=order.id)
        return render(
            request,
            "webshop/payment_failed.html",
            {
                "tracking_token": tracking_token,
                "order_number": order.order_number,
                **_retry_context(order),
            },
            status=502,
        )

    # GEEN redirect naar Mollie: deze view wordt aangeroepen door een
    # formulier-submit ("Opnieuw betalen"), en de CSP heeft form-action 'self'.
    # Browsers passen die toe op de redirect-keten na een submit, dus een 302
    # naar mollie.com werd STIL geweigerd: de knop deed niets. Doorstuurpagina
    # op de eigen host lost dat op, ook zonder JavaScript.
    return render(
        request,
        "webshop/payment_redirect.html",
        {
            "checkout_url": checkout_url,
            "redirect_title": _("Je betaling staat klaar"),
            "redirect_body": _("We sturen je door om bestelling %(nummer)s te betalen.")
            % {"nummer": order.order_number},
        },
    )


def confirmation_ical(request: HttpRequest, tracking_token: str) -> HttpResponse:
    """Generate an iCal (.ics) file for the order pickup/delivery date."""
    order = Order.get_by_tracking_token(tracking_token, tenant=request.tenant)  # type: ignore[attr-defined]
    if not order:
        return HttpResponse(status=404)

    tenant = request.tenant  # type: ignore[attr-defined]
    pickup_date = order.pickup_date
    if not pickup_date:
        return HttpResponse(status=404)

    # Build event
    if order.fulfilment_type == "pickup":
        summary = _("Bestelling ophalen bij %(winkel)s") % {"winkel": tenant.name}
        location = order.pickup_location.name if order.pickup_location else tenant.name
    else:
        summary = _("Bezorging %(winkel)s") % {"winkel": tenant.name}
        location = (
            f"{order.shipping_address_1}, {order.shipping_postcode} {order.shipping_city}"
            if order.shipping_address_1
            else ""
        )

    # Use 09:00-10:00 as default time window
    from datetime import datetime, timedelta

    dt_start = datetime.combine(pickup_date, datetime.min.time().replace(hour=9))
    dt_end = dt_start + timedelta(hours=1)
    now = tz.now()
    uid = f"order-{order.order_number}@{tenant.domain}"
    beschrijving = _("Bestelling %(nummer)s") % {"nummer": order.order_number}

    ical = (
        "BEGIN:VCALENDAR\r\n"
        "VERSION:2.0\r\n"
        "PRODID:-//MadeFlow//BakeryBackoffice//NL\r\n"
        "BEGIN:VEVENT\r\n"
        f"UID:{uid}\r\n"
        f"DTSTAMP:{now:%Y%m%dT%H%M%SZ}\r\n"
        f"DTSTART:{dt_start:%Y%m%dT%H%M%S}\r\n"
        f"DTEND:{dt_end:%Y%m%dT%H%M%S}\r\n"
        f"SUMMARY:{summary}\r\n"
        f"LOCATION:{location}\r\n"
        f"DESCRIPTION:{beschrijving}\r\n"
        "END:VEVENT\r\n"
        "END:VCALENDAR\r\n"
    )

    response = HttpResponse(ical, content_type="text/calendar; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="bestelling-{order.order_number}.ics"'
    return response


@require_POST
@ratelimit(key="ip", rate="5/h", method="POST", block=True)  # type: ignore[untyped-decorator]
def create_consumer_account_view(request: HttpRequest, tracking_token: str) -> HttpResponse:
    """Vraag een account-uitnodiging aan voor de klant van deze bestelling.

    Maakt zelf geen account en logt niemand in: het enige effect is hoogstens
    een mail naar het e-mailadres dat al aan de klant van de order hangt. Wie
    die mailbox opent kiest daar een wachtwoord (`shop_account_setup`). Dat
    sluit de overname waarbij alleen het e-mailadres van een klant al genoeg was
    om op diens klantrecord in te loggen (`docs/audit/REDTEAM_2026-08-19.md` R1).

    Neemt bewust geen invoer aan (ADR-0002: geen `request.body`/`POST`-lees) en
    antwoordt altijd hetzelfde, ook als er al een account is: geen orakel dat
    verklapt welke e-mailadressen een account hebben.
    """
    # audit: geen gebruikersactie - alleen een mailverzoek; de account-aanmaak
    # zelf wordt gelogd in shop_account_setup.
    order = Order.get_by_tracking_token(tracking_token, tenant=request.tenant)  # type: ignore[attr-defined]
    if not order:
        return JsonResponse({"error": "Bestelling niet gevonden."}, status=404)

    tenant = request.tenant  # type: ignore[attr-defined]

    from accounts.services.consumer_invite import send_consumer_account_invite

    send_consumer_account_invite(order, tenant)

    return JsonResponse(
        {
            "ok": True,
            "message": (
                "We hebben een e-mail gestuurd naar het adres van deze bestelling. "
                "Klik op de link in die mail om je account af te maken."
            ),
        }
    )

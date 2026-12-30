"""Email-context bouwers voor de normale order-lifecycle flow.

Bevat: confirmation, new-order-bakery, payment-failed, checkout/payment
reminder, baking reminder, ready-for-pickup, order-shipped.
"""

from __future__ import annotations

import logging
from copy import copy
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from django.db.models import Q
from django.utils.translation import gettext
from django.utils.translation import override as translation_override

from branding.models import BrandKit
from core.services.host_urls import host_url
from notifications.email_queue.render_language import huidige_presentatietaal
from promotions.services.readside import promo_discount_summary

from ._bakker_tip import bakker_tip
from ._brand import (
    MADEFLOW_BRAND_EXTRAS,
    MADEFLOW_TOKENS,
    _get_base_context,
    build_email_context,
    build_madeflow_email_context,
)
from ._helpers import (
    _build_order_lines,
    _build_product_lines,
    _format_date,
    _format_dutch_date,
    _format_price,
    _get_customer_details,
    _get_cutoff_parts,
    _get_delivery_context,
    _get_payment_display,
    _get_pickup_context,
    _get_vat_rate_display,
    _get_voornaam,
    _in_mailtaal,
    _verschil_terug,
    get_random_faq_tip,
)
from .factuurritme import factuurritme_taal
from .verzendmails import post_onderweg_tekst

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from orders.models import Order


VERZENDSOORT_TEKST = {"pakket": "pakket", "brievenbuspakje": "brievenbuspakje"}


def bevestiging_template(order: Order) -> str:
    """De enige plek die de bevestigingstemplate kiest: post, bezorgen of afhalen."""
    if order.fulfilment_type == "delivery" and order.shipping_method:
        return "emails/order_confirmed_post.html"
    if order.fulfilment_type == "delivery":
        return "emails/order_confirmed_delivery.html"
    return "emails/order_confirmed_pickup.html"


def _get_post_context(order: Order) -> dict[str, str]:
    """Verzenddag en soort zending voor de post-bevestiging (docs/features/verzenden-per-post.md).

    Een post-order heeft altijd een verzenddag (tripwire). Ontbreekt hij toch, dan
    een waarschuwing in de log en geen datum in de mail (veilige zin), nooit een crash.
    """
    if order.delivery_date is None:
        logger.warning("post-order %s zonder verzenddag in bevestigingsmail", order.pk)
    return {
        "verzenddag_tekst": _format_dutch_date(order.delivery_date),
        "verzendsoort_tekst": VERZENDSOORT_TEKST.get(order.shipping_method, "pakket"),
    }


@_in_mailtaal
def betaalverzoek_teksten(order: Order, total: str) -> tuple[str, str]:
    """Onderwerp en knoptekst van het betaalverzoek in de mailtaal (77T005).

    Het bedrag is het al opgemaakte `total` uit de bevestigingscontext; NL houdt
    "Betaal nu € 10,50" met gewone spatie.
    """
    from notifications.templatetags.mail_taal import mail_bedrag

    onderwerp = gettext("Betaalverzoek voor je bestelling %(nummer)s") % {
        "nummer": order.order_number or ""
    }
    knop = gettext("Betaal nu %(bedrag)s") % {"bedrag": mail_bedrag(total, "€ ")}
    return onderwerp, knop


@_in_mailtaal
def build_order_confirmation_context(order: Order) -> dict[str, Any]:
    """Build template context for order confirmation email.

    Een cadeauorder krijgt de readonly cadeaukeys; doorgeven heeft een eigen
    mail na het ophalen (``gifts/services/forward_mail.py``).
    """
    tenant = order.tenant
    brandkit = BrandKit.load(tenant)

    if tenant:
        context = build_email_context(order, tenant, brandkit)
    else:
        context = _get_base_context()

    shop_domain = tenant.get_shop_domain() if tenant else ""
    order_lines = _build_order_lines(order, shop_domain)
    if order.fulfilment_type == "delivery":
        fulfilment_context = _get_delivery_context(order)
        if order.shipping_method:
            fulfilment_context.update(_get_post_context(order))
    else:
        fulfilment_context = _get_pickup_context(order)

    reorder_url = ""
    if order.tracking_token and tenant:
        reorder_url = f"{host_url(shop_domain)}/assortiment/?reorder={order.tracking_token}"

    total = _format_price(order.total_incl_vat)
    promo = promo_discount_summary(order)  # actiekorting: al in de regels, regel ter info

    # Account CTA: only show when customer has no active account
    customer_account = None
    create_account_url = ""
    if order.customer_id and tenant:
        from accounts.models import CustomerAccount

        customer_account = CustomerAccount.objects.filter(
            customer=order.customer, tenant=tenant
        ).first()
        if (customer_account is None or not customer_account.is_active) and order.tracking_token:
            create_account_url = (
                f"{host_url(shop_domain)}/bevestiging/{order.tracking_token}/?account=1"
            )

    has_account = customer_account is not None and customer_account.is_active
    recurring_offer = _build_recurring_offer_context(
        order,
        tenant=tenant,
        shop_domain=shop_domain,
        customer_account=customer_account,
    )

    context.update(
        {
            "subject": gettext("Je bestelling is gelukt, %(naam)s!")
            % {"naam": _get_voornaam(order)},
            "preheader": f"Bedankt voor je bestelling {order.order_number}!",
            "order_number": order.order_number or "",
            "order_date": _format_date(order.order_date),
            "customer_name": order.customer.name if order.customer else "",
            "order_lines": order_lines,
            "total_incl_vat": total,
            "subtotal": _format_price(order.total_excl_vat),
            "vat": _format_price(order.vat_amount) if order.vat_amount else "",
            "vat_rate_display": _get_vat_rate_display(order),
            "total": total,
            "promo_discount": (
                {"code": promo.code, "amount": _format_price(promo.amount_incl), "sats": promo.sats}
                if promo
                else None
            ),
            "fulfilment_type": order.fulfilment_type,
            # Recepten (digitale producten) komen per mail; de bevestiging zegt dat erbij.
            "heeft_recepten": order.lines.filter(product__is_digitaal=True).exists(),
            **fulfilment_context,
            "tracking_url": context.get("status_url", ""),
            "reorder_url": reorder_url,
            "payment_method": order.payment_method or "",
            "payment_display": _get_payment_display(order),
            "customer_details": _get_customer_details(order),
            # Delen voor de hele zinnen in _wijzig_deadline.html (73T004).
            "cutoff": _get_cutoff_parts(order, tenant),
            "faq_tip": get_random_faq_tip(tenant, order.pk) if tenant else None,
            "bakker_tip": bakker_tip(order, brandkit, shop_domain) if tenant else None,
            "has_account": has_account,
            "create_account_url": create_account_url,
            **recurring_offer,
        }
    )
    _apply_gift_context(context, order)

    return context


def _apply_gift_context(context: dict[str, Any], order: Order) -> None:
    """Cadeauorder: EUR 0-regel als cadeau, geen account- of herhaalpromotie."""
    from gifts.services.order_mail_context import build_gift_order_mail_context

    gift = build_gift_order_mail_context(order)
    if not gift:
        return
    context.update(gift)
    for line in context["order_lines"]:
        line["is_gift"] = line.get("line_id") == gift["gift_line_id"]
    context.update(
        {
            "subject": gettext("Je cadeaubroodje is besteld"),
            "recurring_offer_show": False,
            "create_account_url": "",
        }
    )
    if order.total <= 0:
        context["payment_display"] = {
            "label": gettext("Betaling"),
            "value": gettext("Niets te betalen"),
            "paid": True,
        }


def _build_recurring_offer_context(
    order: Order,
    *,
    tenant: Any,
    shop_domain: str,
    customer_account: Any,
) -> dict[str, Any]:
    """Bouw het wekelijkse aanbod in een gewone afhaalbevestiging."""
    has_account = customer_account is not None and customer_account.is_active
    context = _empty_recurring_offer_context(has_account)
    if (
        tenant is None
        or order.fulfilment_type != "pickup"
        or order.customer_id is None
        or order.pickup_date is None
        or order.pickup_location_id is None
        or not order.tracking_token
        or not shop_domain
    ):
        return context

    from recurring_orders.models import OrderSchedule

    has_schedule = (
        OrderSchedule.objects.for_tenant(tenant)
        .filter(customer_id=order.customer_id, template_order=order)
        .filter(Q(is_active=True) | Q(awaiting_confirmation=True))
        .exists()
    )
    context["recurring_offer_has_schedule"] = has_schedule
    if has_schedule:
        return context

    if customer_account is not None and not customer_account.is_active:
        return context
    mag, niets_te_betalen = _aanbod_mag_en_niets_te_betalen(tenant, order, customer_account)
    if not mag:
        return context

    from recurring_orders.services.explain import build_recurring_explain
    from recurring_orders.services.mandate_overview import build_order_overview

    pickup_date = order.pickup_date
    overview_order = order
    if isinstance(pickup_date, str):
        pickup_date = date.fromisoformat(pickup_date)
        overview_order = copy(order)
        overview_order.pickup_date = pickup_date
    overview = build_order_overview(overview_order, order.customer, frequency="weekly")
    explain = build_recurring_explain(
        overview,
        eerste_datum=pickup_date + timedelta(days=7),
    )
    if not explain.lines:
        return context

    op_rekening = bool(customer_account is not None and customer_account.allows_on_account)
    context.update(
        {
            "recurring_offer_show": True,
            "recurring_offer_explain": explain,
            "recurring_offer_price_known": all(line.amount is not None for line in overview.lines),
            # Een klant met account zet de afspraak aan op de wijzigpagina van deze
            # bestelling, met het venster "Herhaal automatisch" direct open; de
            # bevestigingspagina toont sinds 4 sep 2026 alleen nog de status. Een gast
            # gaat naar de bevestigingspagina om eerst zijn account aan te maken.
            "recurring_offer_url": (
                f"{host_url(shop_domain)}/account/bestellingen/{order.pk}/wijzig/?herhalen=1"
                if customer_account is not None
                else f"{host_url(shop_domain)}/bevestiging/{order.tracking_token}/"
            ),
            # Een rekening-klant kiest in de shop zelf tussen op rekening en incasso; de
            # mail noemt het factuurritme van zijn account (`factuurritme`).
            "recurring_offer_pays_on_account": op_rekening,
            "recurring_offer_niets_te_betalen": niets_te_betalen,
            # In de mailtaal (77T019); NL ongewijzigd ("1x per maand").
            "recurring_offer_factuurritme": factuurritme_taal(
                order.customer, incasso=not op_rekening
            ),
        }
    )
    return context


def _aanbod_mag_en_niets_te_betalen(
    tenant: Any, order: Order, customer_account: Any
) -> tuple[bool, bool]:
    """Mag het aanbod in de mail, en kost deze bestelling de klant echt niets?

    Kost hij niets (100% korting, afhalen, bedrag nul: ``nulpad_voor_bestelling``), dan
    loopt de vaste bestelling zonder incasso en zegt de mail "Niets te betalen"
    (besluit van de productowner 14 nov 2026, 3a). Anders dezelfde poort als de knop: een account
    via ``can_start_recurring``, een gast via de incassopoort. Muteert niets.
    """
    from recurring_orders.services.self_start import nulpad_voor_bestelling

    niets_te_betalen = nulpad_voor_bestelling(customer_account, order)
    if niets_te_betalen:
        return True, True
    if customer_account is not None:
        from recurring_orders.services.self_start import can_start_recurring

        return can_start_recurring(tenant, order.customer, customer_account), False
    from recurring_orders.services.mandate import direct_debit_refusal_reason

    return direct_debit_refusal_reason(tenant, order.customer) is None, False


def _empty_recurring_offer_context(has_account: bool) -> dict[str, Any]:
    return {
        "recurring_offer_show": False,
        "recurring_offer_has_account": has_account,
        "recurring_offer_has_schedule": False,
        "recurring_offer_explain": None,
        "recurring_offer_price_known": False,
        "recurring_offer_url": "",
        "recurring_offer_pays_on_account": False,
        "recurring_offer_niets_te_betalen": False,
    }


@_in_mailtaal
def build_order_modified_context(order: Order) -> dict[str, Any]:
    """Build template context voor de wijzigings-bevestigingsmail (COMMIT_18).

    Hergebruikt order_confirmation-context maar overschrijft subject + preheader
    + intro voor de gewijzigd-flow. Wist payment-vermelding want voor een
    wijziging is de oorspronkelijke betaalmethode niet relevant - en
    vermelding "voldaan via iDeal" is misleidend als de wijziging direct is
    toegepast (onder bijbetal-grens) of de bijbetaling nog loopt.
    """
    context = build_order_confirmation_context(order)
    context["recurring_offer_show"] = False
    voornaam = _get_voornaam(order)
    context.update(
        {
            "subject": gettext("Je wijziging is verwerkt, %(naam)s!") % {"naam": voornaam},
            "preheader": f"Bestelling {order.order_number} - de wijziging is doorgevoerd.",
            "intro_text": gettext(
                "We hebben je wijziging verwerkt. Hier is je bijgewerkte bestelling:"
            ),
            "payment_method": "",
            "payment_display": "",
            "verschil_terug": _verschil_terug(order),
        }
    )
    return context


def build_new_order_bakery_context(order: Order) -> dict[str, Any]:
    """Build template context for new order notification to bakery (MadeFlow branding)."""
    tenant = order.tenant

    if tenant:
        context = build_madeflow_email_context(order, tenant)
    else:
        context = {**MADEFLOW_TOKENS, **MADEFLOW_BRAND_EXTRAS}

    shop_domain = tenant.get_shop_domain() if tenant else ""
    order_lines = _build_order_lines(order, shop_domain)
    pickup = _get_pickup_context(order)
    total = _format_price(order.total_incl_vat)

    customer = order.customer
    customer_name = customer.name if customer else ""
    # De bakkersmail is Nederlands: het betaalwijzelabel (gettext_lazy) volgt anders de taal
    # van het verzoek of de medewerker die de bestelling aanmaakt.
    with translation_override(huidige_presentatietaal()):
        payment_method_display = str(order.payment_method_label)

    context.update(
        {
            "subject": f"Nieuwe bestelling ontvangen: {order.order_number}",
            "preheader": f"{customer_name} - {order.fulfilment_type} - € {total}",
            "order_number": order.order_number or "",
            "customer_name": customer_name,
            "customer_email": customer.email if customer else "",
            "customer_phone": customer.phone if customer else "",
            "item_count": order.lines.count(),
            "payment_method_display": payment_method_display,
            "order_lines": order_lines,
            "total_incl_vat": total,
            "subtotal": _format_price(order.total_excl_vat),
            "vat": _format_price(order.vat_amount) if order.vat_amount else "",
            "total": total,
            "transaction_fee": "",
            "net_amount": "",
            "fulfilment_type": order.fulfilment_type,
            **pickup,
            "backoffice_url": "",
        }
    )

    return context


@_in_mailtaal
def build_payment_failed_context(order: Order, retry_url: str = "") -> dict[str, Any]:
    """Context voor "betaling mislukt"; onderwerp in de mailtaal (77T012), emoji los."""
    tenant = order.tenant
    brandkit = BrandKit.load(tenant)

    if tenant:
        context = build_email_context(order, tenant, brandkit)
    else:
        context = _get_base_context()

    total = _format_price(order.total_incl_vat)

    context.update(
        {
            "subject": gettext("Je betaling is niet gelukt") + " \U0001f615",
            "preheader": "Je bestelling is wel voor je bewaard - probeer het opnieuw",
            "order_number": order.order_number or "",
            "customer_name": order.customer.name if order.customer else "",
            "order_lines": _build_order_lines(order, tenant.get_shop_domain() if tenant else ""),
            "total_incl_vat": total,
            "subtotal": _format_price(order.total_excl_vat),
            "vat": _format_price(order.vat_amount) if order.vat_amount else "",
            "vat_rate_display": _get_vat_rate_display(order),
            "total": total,
            "retry_url": retry_url,
        }
    )

    return context


@_in_mailtaal
def build_checkout_reminder_context(order: Order, retry_url: str = "") -> dict[str, Any]:
    """Context voor de checkoutherinnering (1 uur, zachte toon); onderwerp in de mailtaal (77T012)."""
    tenant = order.tenant
    brandkit = BrandKit.load(tenant)

    if tenant:
        context = build_email_context(order, tenant, brandkit)
    else:
        context = _get_base_context()

    order_lines = _build_order_lines(order, tenant.get_shop_domain() if tenant else "")

    first_line = order.lines.select_related("product").first()
    first_product = first_line.product.name if first_line and first_line.product else ""
    line_count = len(order_lines)

    subject = gettext("Je bestelling staat nog open!")

    total = _format_price(order.total_incl_vat)

    context.update(
        {
            "subject": subject,
            "preheader": "Je was er bijna!",
            "order_number": order.order_number or "",
            "customer_name": order.customer.name if order.customer else "",
            "order_lines": order_lines,
            "total_incl_vat": total,
            "subtotal": _format_price(order.total_excl_vat),
            "vat": _format_price(order.vat_amount) if order.vat_amount else "",
            "vat_rate_display": _get_vat_rate_display(order),
            "total": total,
            "retry_url": retry_url,
            "first_product": first_product,
            "line_count": line_count,
        }
    )

    return context


@_in_mailtaal
def build_payment_reminder_context(order: Order, retry_url: str = "") -> dict[str, Any]:
    """Context voor de betaalherinnering (24 uur); onderwerp in de mailtaal (77T013), emoji los."""
    tenant = order.tenant
    brandkit = BrandKit.load(tenant)

    if tenant:
        context = build_email_context(order, tenant, brandkit)
    else:
        context = _get_base_context()

    total = _format_price(order.total_incl_vat)

    context.update(
        {
            "subject": gettext("Herinnering: Je bestelling staat nog open!") + " \U0001f60a",
            "preheader": "Rond je bestelling af, dan gaan wij er direct mee aan de slag!",
            "order_number": order.order_number or "",
            "customer_name": order.customer.name if order.customer else "",
            "order_lines": _build_order_lines(order, tenant.get_shop_domain() if tenant else ""),
            "total_incl_vat": total,
            "subtotal": _format_price(order.total_excl_vat),
            "vat": _format_price(order.vat_amount) if order.vat_amount else "",
            "vat_rate_display": _get_vat_rate_display(order),
            "total": total,
            "retry_url": retry_url,
            "deadline_text": "binnen 24 uur",
        }
    )

    return context


@_in_mailtaal
def build_baking_reminder_context(order: Order) -> dict[str, Any]:
    """Context voor de bakherinnering (productnamen, geen prijzen); onderwerp in de mailtaal (77T013)."""
    tenant = order.tenant
    brandkit = BrandKit.load(tenant)

    if tenant:
        context = build_email_context(order, tenant, brandkit, email_type="baking_reminder")
    else:
        context = _get_base_context()

    pickup = _get_pickup_context(order)

    context.update(
        {
            "subject": gettext("Vannacht gaan we voor je bakken!"),
            "preheader": "Vannacht gaan we met je bestelling aan de slag.",
            "order_number": order.order_number or "",
            "customer_name": order.customer.name if order.customer else "",
            "product_lines": _build_product_lines(
                order, tenant.get_shop_domain() if tenant else ""
            ),
            **pickup,
        }
    )

    return context


@_in_mailtaal
def build_ready_for_pickup_context(order: Order) -> dict[str, Any]:
    """Build context for ready-for-pickup notification.

    Onderwerp in de presentatietaal van de mail (77T008), daarbuiten NL; de emoji's staan
    los van de vertaalde zin.
    """
    tenant = order.tenant
    brandkit = BrandKit.load(tenant)

    if tenant:
        context = build_email_context(order, tenant, brandkit)
    else:
        context = _get_base_context()

    pickup_location = order.pickup_location
    location_name = pickup_location.name if pickup_location else ""

    maps_link = ""
    if pickup_location and pickup_location.address:
        maps_link = (
            f"https://www.google.com/maps/dir/?api=1&destination={quote(pickup_location.address)}"
        )

    faq_tip = None
    if tenant:
        faq_tip = get_random_faq_tip(tenant, order.pk)

    pickup = _get_pickup_context(order)

    context.update(
        {
            "subject": gettext("Je bestelling ligt klaar!") + " \U0001f956\U0001f525\U0001f60a",
            "preheader": f"Ophalen bij {location_name} - Tot straks!",
            "order_number": order.order_number or "",
            "customer_name": order.customer.name if order.customer else "",
            "product_lines": _build_product_lines(
                order, tenant.get_shop_domain() if tenant else ""
            ),
            "location_name": location_name,
            **pickup,
            "maps_link": maps_link,
            "faq_tip": faq_tip,
        }
    )

    return context


@_in_mailtaal
def build_order_shipped_context(order: Order) -> dict[str, Any]:
    """Build context for pakket-verzonden email (delivery orders, template #7).

    Onderwerp, preheader en knop in de mailtaal (76T001); bij post komen onderwerp en
    tekst van de bakkerij of uit onze standaard (``post_onderweg_tekst``).
    """
    tenant = order.tenant
    brandkit = BrandKit.load(tenant)

    if tenant:
        context = build_email_context(order, tenant, brandkit)
    else:
        context = _get_base_context()

    track_trace_code = order.track_trace_code or ""
    track_trace_url = order.track_trace_url or ""

    # CTA: track & trace URL als beschikbaar, anders statuspagina
    cta_url = track_trace_url or context.get("status_url", "")
    cta_text = gettext("Volg je pakket") if track_trace_url else gettext("Bekijk je bestelling")

    context.update(
        {
            "subject": gettext("Je bestelling is onderweg! (#%(nummer)s)")
            % {"nummer": order.order_number},
            "preheader": gettext("Bestelling %(nummer)s is verzonden")
            % {"nummer": order.order_number},
            "order_number": order.order_number or "",
            "customer_name": order.customer.name if order.customer else "",
            "track_trace_code": track_trace_code,
            "track_trace_url": track_trace_url,
            "cta_url": cta_url,
            "cta_text": cta_text,
        }
    )
    if order.shipping_method and context.get("status_url"):
        # Post (verzendkoppeling.md): de knop gaat naar de eigen statuspagina, PostNL
        # alleen als kleine extra link. Andere bezorgingen houden de context van hierboven.
        context.update(
            {
                "is_post": True,
                "cta_url": context["status_url"],
                "cta_text": gettext("Volg je pakje"),
                "postnl_url": track_trace_url if track_trace_url.startswith("https://") else "",
                **post_onderweg_tekst(order),
            }
        )

    return context

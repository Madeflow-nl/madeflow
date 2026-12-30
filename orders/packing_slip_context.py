"""
Centralized pack slip context builder.

This module ensures the pack slip recipient contract is ALWAYS maintained.
Any changes to the pack slip should go through this module to prevent
the address system from breaking.

CONTRACT:
The pack slip partial template expects these context variables:
- recipient_company
- recipient_person
- recipient_email
- recipient_phone
- recipient_address_lines (list of strings)
- recipient_address_label (string)

This module enforces this contract so it cannot be broken by accidental changes.
"""

from datetime import date
from decimal import Decimal
from typing import Any

from django.utils import translation
from django.utils.translation import gettext

from branding.services import (
    get_brandkit,
    is_brandkit_enabled,
)
from branding.services_packbon import (
    get_packbon_logo,
    get_packbon_paper_size,
    get_packbon_show_prices,
)
from core.language_policy import normalize_language
from products.services.verzendproduct import TOESLAG_SOORT
from site_settings.services import get_bakery_settings

from .models import Order, OrderLine
from .utils import get_packing_slip_recipient_block


def drop_digitale_regels(order_lines: list[OrderLine]) -> list[OrderLine]:
    """Laat recepten per mail (digitale producten) weg uit de pakbon: die gaan niet in de doos.

    Pure functie, geen DB-hit (``product`` zit in ``select_related`` bij alle callers).
    """
    return [line for line in order_lines if not (line.product and line.product.is_digitaal)]


def drop_zero_shipping_lines(order_lines: list[OrderLine]) -> list[OrderLine]:
    """Laat verzendkosten-regels met bedrag 0,00 weg uit de pakbon.

    Verzendkosten is een Product met ``is_shipping_fee=True`` dat als gewone
    OrderLine op de order staat. Een "Verzendkosten 0,00"-regel slaat nergens op
    (afhaalorder, gratis bezorging), dus die laten we van de pakbon weg. Een
    verzendkosten-regel met een bedrag > 0 blijft staan, net als de factuur al doet.

    Filtert UITSLUITEND op ``is_shipping_fee`` + bedrag 0; een gratis regulier
    product (bv. een weggevertje) blijft zichtbaar. Pure functie: geeft een nieuwe
    lijst terug, muteert de input niet. Geen DB-hit (``product`` zit in
    ``select_related`` bij alle callers).
    """
    return [
        line
        for line in order_lines
        if not (
            line.product is not None
            and line.product.is_shipping_fee
            and line.display_total_incl_vat == 0
        )
    ]


def split_shipping_lines(
    order_lines: list[OrderLine],
) -> tuple[list[OrderLine], list[OrderLine]]:
    """Splits de regels in (producten, verzendkosten).

    Verzendkosten horen niet tussen de producten met een vinkvak: de inpakker telt ze
    niet. De renderers zetten ze als eigen regel vlak boven het totaal. Pure functie.
    """
    producten = [line for line in order_lines if not _is_shipping(line)]
    verzend = [line for line in order_lines if _is_shipping(line)]
    return producten, verzend


def _is_shipping(line: OrderLine) -> bool:
    return bool(line.product is not None and line.product.is_shipping_fee)


def shipping_label(line: OrderLine) -> str:
    """Tekst voor de verzendregel, bv. "Verzendkosten (Pakket)"; in de actieve (pakbon)taal."""
    naam = (line.product.name if line.product else "").strip()
    if line.product is not None and line.product.shipping_kind == TOESLAG_SOORT:
        return naam or gettext("Toeslag kleine bestelling")
    if not naam or "verzend" in naam.lower():
        return naam or gettext("Verzendkosten")
    return gettext("Verzendkosten (%(naam)s)") % {"naam": naam}


def _pickup_time_window(order: Order) -> str:
    """Geef het tijdsblok als "10:00 - 11:00" voor de pakbon, of "" zonder slot.

    Hergebruikt de display-helper uit COMMIT_7 met pakbon-scheiding " - "
    (koppelteken met spaties). 1 query (``build_slot_lookup``) per pakbon.

    Fail-closed op de kill switch (COMMIT_10): staat de tijdsblokken-feature uit,
    dan tonen we niets - ook niet voor een order die historisch nog een
    ``pickup_time_start`` heeft. "Feature uit" = alsof de functie nooit bestond.
    """
    if not order.tenant.time_slots_enabled:
        return ""

    from orders.services.slot_display import build_slot_lookup, format_pickup_time_window

    return format_pickup_time_window(order, build_slot_lookup(order.tenant), sep=" - ")


def pakbontaal(order: Order) -> str:
    """Taal van de pakbon: de ordertaal (besluit productowner 2026-11-17, 65T007); anders NL."""
    return normalize_language(getattr(order, "language", None)) or "nl"


def build_packing_slip_context(
    order: Order,
    order_lines: list[OrderLine],
    pakbon_number: str,
    pickup_date: date | None,
    notes: str,
    total_quantity: int,
    total_amount: Decimal,
    sort_label: str = "",
) -> dict[str, Any]:
    """
    Build the complete context for a packing slip template.

    This function is the SINGLE SOURCE OF TRUTH for pack slip context.
    It ensures the recipient address contract is always maintained.

    Args:
        order: Order instance
        order_lines: List of OrderLine instances
        pakbon_number: Packing slip number string
        pickup_date: Date object
        notes: Notes string
        total_quantity: Total quantity integer
        total_amount: Total amount Decimal (incl. VAT)
        sort_label: optional NL footer-label ("Gesorteerd op: ..."). Empty
            string -> no footer rendered. Default empty for backwards-compat
            with callers that predate the sort-strategy feature.

    Returns:
        Dict with all context variables needed by packing_slip_partial.html

    Raises:
        AssertionError: If the contract is violated (in DEBUG mode)

    Let op: ``total_quantity`` en ``total_amount`` worden NA de shipping-filter
    herleid uit de gefilterde regels. De callers berekenen ze vooraf uit de
    ongefilterde lijst en geven ze mee, maar zouden een weggelaten verzendkosten-
    eenheid (aantal 1, bedrag 0) anders blijven meetellen in het aantal. De
    meegegeven waarden worden dus overschreven; herleiding gebruikt
    ``OrderLine.display_total_incl_vat`` (``stukprijs incl × aantal``), exact de
    bedragen die de renderer per regel afdrukt, zodat het pakbon-eindtotaal
    optelt tot wat er op de regels staat - ook bij een split, waar de per-tarief
    BTW-afronding ``total_price + total_tax`` een cent van ``stukprijs × aantal``
    laat afwijken. De factuur/het ordertotaal blijft leidend voor de boeken (en
    mag door die afronding een cent verschillen); een pakbon klopt met zichzelf.
    """
    # Verzendkosten-regel met 0,00 hoort niet op de pakbon (zie drop_zero_shipping_lines).
    # Filter centraal zodat beide renderers + de management-command het erven, en
    # herleid de totalen uit de gefilterde lijst (meegegeven params worden overschreven).
    # total_amount = som van display_total_incl_vat: precies wat de renderer per
    # regel toont, zodat de pakbon met zichzelf optelt (Optie A, pakbon != factuur).
    # Verzendkosten > 0 staan los onderaan (shipping_lines): niet in het aantal, wel in het totaal.
    order_lines, shipping_lines = split_shipping_lines(
        drop_digitale_regels(drop_zero_shipping_lines(order_lines))
    )
    total_quantity = sum((line.quantity or 0) for line in order_lines)
    total_amount = sum(
        (line.display_total_incl_vat for line in order_lines + shipping_lines), Decimal("0.00")
    )

    # Get recipient block (enforces address resolution contract)
    # Labels in de context alvast in de ordertaal; de renderer leest `document_language` (65T007).
    taal = pakbontaal(order)
    with translation.override(taal):
        recipient = get_packing_slip_recipient_block(order)
        tel, email = gettext("Tel: %(telefoon)s"), gettext("Email: %(email)s")

    # Safety fallback: recipient "person" must never be empty if we have a customer.
    # This does NOT change address/company priority rules; it only prevents "empty pakbon".
    person_value = recipient.get("person") or ""
    recipient_person = str(person_value).strip()
    if not recipient_person and getattr(order, "customer", None) is not None:
        recipient_person = (getattr(order.customer, "name", "") or "").strip()

    # Safety fallback: recipient "company" must never be empty if order/customer has a company.
    # This does NOT change address priority; it only ensures B2B is never anonymous.
    company_value = recipient.get("company") or ""
    recipient_company = str(company_value).strip()
    if not recipient_company:
        billing_company = (getattr(order, "billing_company", "") or "").strip()
        shipping_company = (getattr(order, "shipping_company", "") or "").strip()
        customer_company = (
            getattr(getattr(order, "customer", None), "company_name", "") or ""
        ).strip()
        recipient_company = billing_company or shipping_company or customer_company

    # Get branding settings (with fallback)
    tenant = order.tenant
    bakery_settings = get_bakery_settings(tenant)
    packbon_logo = get_packbon_logo(tenant) if is_brandkit_enabled() else bakery_settings.logo
    # BrandKit fields directly (bypass BakerySettings fallbacks)
    packbon_footer_text = ""
    packbon_company_block: str | None = None
    packbon_header_text_2 = ""
    packbon_logo_groot = False
    if is_brandkit_enabled():
        kit = get_brandkit(tenant)
        if kit:
            packbon_footer_text = kit.packbon_footer_text or ""
            if kit.packbon_company_block_text:
                packbon_company_block = kit.packbon_company_block_text
            packbon_header_text_2 = kit.packbon_header_text_2 or ""
            packbon_logo_groot = kit.packbon_logo_groot

    # Fallback: use BakerySettings footer_right_text when BrandKit is empty/disabled
    if not packbon_footer_text:
        packbon_footer_text = bakery_settings.footer_right_text or ""

    # Fallback: build company block from Tenant fields when BrandKit override is empty
    if not packbon_company_block:
        _company_lines: list[str] = []
        if tenant.company_name:
            _company_lines.append(tenant.company_name)
        if tenant.company_address:
            _company_lines.append(tenant.company_address)
        _city_line = f"{tenant.company_postcode} {tenant.company_city}".strip()
        if _city_line:
            _company_lines.append(_city_line)
        if tenant.company_phone:
            _company_lines.append(tel % {"telefoon": tenant.company_phone})
        if tenant.notification_email:
            _company_lines.append(email % {"email": tenant.notification_email})
        if _company_lines:
            packbon_company_block = "\n".join(_company_lines)

    packbon_show_prices_flag = get_packbon_show_prices(tenant) if is_brandkit_enabled() else True

    # Build context with explicit contract enforcement
    context = {
        # Order data
        "order": order,
        "order_lines": order_lines,
        "shipping_lines": shipping_lines,
        "pakbon_number": pakbon_number,
        "pickup_date": pickup_date,
        "pickup_time_window": _pickup_time_window(order),
        "customer": order.customer,
        "pickup_location": order.pickup_location,
        "notes": notes,
        "total_quantity": total_quantity,
        "total_amount": total_amount,
        # Recipient block (CONTRACT - do not change these keys)
        "recipient_company": recipient_company,
        "recipient_person": recipient_person,
        "recipient_email": recipient["email"],
        "recipient_phone": recipient["phone"],
        "recipient_address_lines": recipient["address_lines"],
        "recipient_address_label": recipient["address_label"],
        "company_name": recipient_company,
        # Bakery settings (always included for backward compatibility)
        "bakery_settings": bakery_settings,
        # BrandKit settings (with fallback to bakery_settings)
        "packbon_logo": packbon_logo,
        "packbon_footer_text": packbon_footer_text,
        "packbon_header_text_2": packbon_header_text_2,
        "packbon_company_block": packbon_company_block,
        "packbon_show_prices": packbon_show_prices_flag,
        "packbon_logo_groot": packbon_logo_groot,
        "packbon_paper_size": get_packbon_paper_size(tenant) if is_brandkit_enabled() else "A5",
        # Sort-footer (COMMIT_4): leeg = geen voettekst tonen.
        "sort_label": sort_label,
        "document_language": taal,
        "show_sort_info": bool(sort_label),
    }

    # Ensure running company name never leaks Order.billing_* when Customer Address is preferred
    context["company_name"] = context.get("recipient_company", "") or ""

    # Company name for bottom margin (only if customer/order has company name)
    # Priority: customer.company_name -> order.billing_company -> None
    #
    # VERIFICATION TEST:
    # 1. Create order with customer.company_name set -> should show in bottom-left
    # 2. Create order with only order.billing_company set -> should show in bottom-left
    # 3. Create order with neither set -> should NOT show company name
    # 4. Check PDF: company name appears bold (700) in bottom-left margin with 2mm padding from edge
    company_name = ""
    if order.customer_id:
        # Check if Customer model has company_name field
        customer_company = getattr(order.customer, "company_name", None)
        if customer_company and customer_company.strip():
            company_name = customer_company.strip()

    if not company_name:
        # Fall back to order.billing_company
        billing_company = getattr(order, "billing_company", None)
        if billing_company and billing_company.strip():
            company_name = billing_company.strip()

    context["company_name"] = company_name

    _als_laadlijst(context, order, taal)

    # Contract validation (in DEBUG mode, catches issues early)
    import django.conf

    if django.conf.settings.DEBUG:
        _validate_context_contract(context)

    return context


def _als_laadlijst(context: dict[str, Any], order: Order, taal: str) -> None:
    """Interne bestelling: een laadlijst zonder prijzen, met het eigen verkooppunt als ontvanger.

    Geen klantgegevens (de klant is de systeemklant van het punt) en geen adresblok:
    de puntnaam staat al onder de titel. De ontvangervelden wijzen toch naar het
    punt, voor wie ze los leest.
    """
    if not order.is_intern:
        return
    punt = order.pickup_location
    naam = punt.name if punt else ""
    adres = [r.strip() for r in (punt.address if punt else "").splitlines() if r.strip()]
    with translation.override(taal):
        titel, nummer, label = (
            gettext("Laadlijst"),
            gettext("Laadlijst nr:"),
            gettext("Verkooppunt"),
        )
    context.update(
        document_title=titel,
        nummer_label=nummer,
        packbon_show_prices=False,
        recipient_company="",
        recipient_person=naam,
        recipient_email="",
        recipient_phone="",
        recipient_address_lines=adres or [naam],
        recipient_address_label=label,
        company_name="",
        pickup_location=None,
        # De productowner 17 dec 2026: de puntnaam staat al onder de titel, geen adresblok.
        toon_adresblok=False,
    )


def _validate_context_contract(context: dict[str, Any]) -> None:
    """
    Validate that the context contains all required recipient fields.

    This is a safety check to catch contract violations during development.
    """
    required_keys = [
        "recipient_company",
        "recipient_person",
        "recipient_email",
        "recipient_phone",
        "recipient_address_lines",
        "recipient_address_label",
    ]

    missing_keys = [key for key in required_keys if key not in context]
    if missing_keys:
        raise AssertionError(
            f"Pack slip context contract violation: missing keys {missing_keys}. "
            f"This should never happen - use build_packing_slip_context() to build context."
        )

    # Validate types
    if not isinstance(context["recipient_address_lines"], list):
        raise AssertionError(
            f"recipient_address_lines must be a list, got {type(context['recipient_address_lines'])}"
        )

    if not isinstance(context["recipient_address_label"], str):
        raise AssertionError(
            f"recipient_address_label must be a string, got {type(context['recipient_address_label'])}"
        )

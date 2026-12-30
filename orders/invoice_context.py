"""
Invoice context builder.

Thin layer that reads frozen snapshots from Invoice and combines
with live tenant/branding layout and Payment model data.

No calculations — all amounts are pre-computed strings from snapshots.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy, pgettext, pgettext_lazy

from core.exceptions import InvoiceValidationError
from core.logging import get_logger
from orders.services.factuur_saldo import FactuurSaldo, factuur_saldo

if TYPE_CHECKING:
    from orders.models import Invoice, Order

logger = get_logger(__name__)

# Verzamelfacturen met meer dan dit aantal orders worden in compacte modus
# gerenderd (1 regel per order i.p.v. individuele productregels).
COMPACT_THRESHOLD = 10


def build_invoice_context(invoice: Invoice) -> dict[str, Any]:
    """
    Bouw complete context voor factuur-PDF.

    Leest inhoudelijke data uit Invoice snapshots (bevroren).
    Leest layout/branding uit Tenant + BrandKit (live, mag muteren).
    Leest betaalstatus uit Payment model (live, mag muteren).

    Bedragen zijn strings door hele keten (Decimal-veilig).

    Raises:
        InvoiceValidationError: bij ontbrekende verplichte data
    """
    from branding.models import BrandKit
    from orders.services.factuur_orders import factuur_orders

    # --- Contract-validatie ---
    # Credit notes hebben geen gekoppelde orders
    orders: list[Order] = []
    if not invoice.is_credit_note:
        # Een aanvullende factuur hoort bij de bestelling van zijn origineel.
        orders = factuur_orders(invoice)
        if not orders:
            raise InvoiceValidationError(
                "Invoice heeft geen gekoppelde orders",
                invoice_number=invoice.invoice_number,
            )

    if not invoice.line_items:
        raise InvoiceValidationError(
            "Invoice heeft lege line_items",
            invoice_number=invoice.invoice_number,
        )

    if not invoice.recipient_snapshot:
        raise InvoiceValidationError(
            "Invoice heeft lege recipient_snapshot",
            invoice_number=invoice.invoice_number,
        )

    tenant = invoice.tenant
    if not (tenant.name or "").strip():
        raise InvoiceValidationError(
            "Tenant heeft geen naam",
            invoice_number=invoice.invoice_number,
        )

    missing: list[str] = []
    if not (tenant.kvk_number or "").strip():
        missing.append("kvk_number")
    if not (tenant.btw_number or "").strip():
        missing.append("btw_number")
    if not (tenant.iban or "").strip():
        missing.append("iban")
    if missing:
        raise InvoiceValidationError(
            f"Tenant mist verplichte velden: {', '.join(missing)}",
            invoice_number=invoice.invoice_number,
        )

    # --- Bevroren data uit Invoice snapshots ---
    recipient = invoice.recipient_snapshot

    # Verzending uit line_items; een verzamelfactuur heeft per order een eigen verzendregel.
    shipping_total = Decimal("0.00")
    for item in invoice.line_items:
        if item.get("type") == "order_header":
            continue
        if item.get("is_shipping"):
            shipping_total += Decimal(item["line_total"])
    shipping_amount = str(shipping_total)
    # Subtotaal = de autoritatieve grondslag van de factuur min verzending, niet de som
    # van de per regel afgeronde excl-bedragen. In de incl-stand (prijzen incl. btw)
    # scheelde dat een cent: 48,16 + 4,33 btw = 52,49 onder een totaal van 52,50
    # (order 2026-0149). Zo sluit subtotaal + verzending + btw altijd op het totaal.
    subtotal_products = invoice.total_excl_vat - shipping_total

    # --- Order groepering (verzamelfactuur) ---
    order_groups = _build_order_groups(invoice.line_items)
    is_multi_order = len(order_groups) > 1
    is_compact_mode = len(order_groups) > COMPACT_THRESHOLD

    # --- Live data ---
    brandkit = BrandKit.load(tenant)
    logo_path = _resolve_logo_path(brandkit)

    saldo = factuur_saldo(invoice)

    # Credit notes hebben geen betaalcontext
    if orders:
        payment_ctx = _build_payment_context(orders, saldo, _eigen_betalingen(invoice))
        payment_ctx["payment_link_url"] = invoice.payment_link_url or ""
    else:
        payment_ctx = {
            "payment_is_paid": False,
            "payment_method_display": "",
            "payment_status_display": "",
            "mollie_payment_id": None,
            "paid_at": None,
            "payment_link_url": "",
        }
    payment_ctx.update(_build_pay_page_context(invoice))

    # Betaalinstructie velden
    payment_terms_days = brandkit.invoice_payment_terms_days
    bank_account_display = (
        (tenant.bank_account_name or "").strip()
        or (tenant.company_name or "").strip()
        or (tenant.name or "").strip()
    )

    # Credit note referentie
    credit_for = invoice.credit_for if invoice.is_credit_note else None

    context: dict[str, Any] = {
        # TENANT (object – used by PDF renderer for BrandKit lookup)
        "tenant": tenant,
        # FACTUUR META
        "invoice_number": invoice.invoice_number,
        "invoice_date": invoice.invoice_date,
        "due_date": invoice.due_date,
        "invoice_status": invoice.status,
        "order_numbers": [o.order_number for o in orders],
        # CREDIT NOTE
        "is_credit_note": invoice.is_credit_note,
        "credit_for_number": credit_for.invoice_number if credit_for else "",
        "credit_for_date": credit_for.invoice_date if credit_for else None,
        "correction_reason": invoice.correction_reason,
        "aanvulling_op_number": _aanvulling_op_nummer(invoice),
        # BEDRIJFSBLOK (live - layout)
        "tenant_name": (tenant.name or "").strip(),
        "tenant_address": (tenant.company_address or "").strip(),
        "tenant_postcode": (tenant.company_postcode or "").strip(),
        "tenant_city": (tenant.company_city or "").strip(),
        "tenant_phone": (tenant.company_phone or "").strip(),
        "tenant_email": (tenant.notification_email or "").strip(),
        # LOGO (live - layout)
        "packbon_logo_path": logo_path,
        # KLANTBLOK (bevroren)
        "recipient_company": recipient.get("company", ""),
        "recipient_person": recipient.get("person", ""),
        "recipient_email": recipient.get("email", ""),
        "recipient_phone": recipient.get("phone", ""),
        "recipient_address_lines": recipient.get("address_lines", []),
        "recipient_vat_id": recipient.get("vat_id", ""),
        "recipient_kvk_number": recipient.get("kvk_number", ""),
        # ORDERREGELS (bevroren, strings)
        "invoice_lines": invoice.line_items,
        # ORDER GROEPERING (voor verzamelfacturen)
        "order_groups": order_groups,
        "is_multi_order": is_multi_order,
        "is_compact_mode": is_compact_mode,
        # PRIJSOPBOUW (bevroren, strings)
        "subtotal_excl_vat": str(subtotal_products),
        "vat_lines": invoice.vat_breakdown,
        "shipping_amount": shipping_amount,
        "total_incl_vat": str(invoice.total_incl_vat),
        # Deels betaald (splitsen aan de kassa): het betaalde deel eraf, de rest open.
        **_saldo_context(saldo),
        # BETAALBLOK (live)
        **payment_ctx,
        # BETAALSECTIE (live)
        "payment_terms_days": payment_terms_days,
        "bank_account_display": bank_account_display,
        # WETTELIJKE FOOTER (live - layout)
        "legal_kvk": (tenant.kvk_number or "").strip(),
        "legal_btw": (tenant.btw_number or "").strip(),
        "legal_iban": (tenant.iban or "").strip(),
    }

    logger.debug(
        "invoice_context_built",
        invoice_number=invoice.invoice_number,
        num_lines=len(invoice.line_items),
        num_vat_rates=len(invoice.vat_breakdown),
    )

    return context


def _build_order_groups(line_items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Groepeer line_items per order op basis van order_header entries.

    Retourneert een lijst van dicts:
        {
            "order_number": str,
            "order_date": str,
            "order_total": str,
            "items": [<line_item dicts>],
            "item_count": int,  # aantal niet-shipping items
        }

    Bij 1-order facturen (geen order_header) is de lijst leeg.
    """
    groups: list[dict[str, Any]] = []
    current_group: dict[str, Any] | None = None

    for item in line_items:
        if item.get("type") == "order_header":
            current_group = {
                "order_number": item.get("order_number", ""),
                "order_date": item.get("order_date", ""),
                "order_total": item.get("order_total", "0.00"),
                "items": [],
                "item_count": 0,
            }
            groups.append(current_group)
        elif current_group is not None:
            current_group["items"].append(item)
            if not item.get("is_shipping"):
                current_group["item_count"] += 1

    return groups


def _resolve_logo_path(brandkit: Any) -> str | None:
    """Resolve logo naar absoluut pad op disk.

    Fallback chain: packbon_logo -> logo -> None.
    Zelfde logica als pdf_service.py voor pakbonnen.
    """
    import os

    from django.conf import settings

    media_root = str(getattr(settings, "MEDIA_ROOT", ""))
    if not media_root or not os.path.exists(media_root):
        return None

    # Probeer packbon_logo, dan logo
    for field in (brandkit.packbon_logo, brandkit.logo):
        if field and hasattr(field, "name") and field.name:
            path = os.path.join(media_root, field.name)
            if os.path.exists(path):
                return path

    return None


def _build_pay_page_context(invoice: Invoice) -> dict[str, Any]:
    """Context voor de online-kaarten (iDEAL | Wero, Bitcoin) in de sectie "Betalen".

    ``pay_page_url`` is leeg zodra er niets te betalen valt (creditnota, al
    betaald, geen token) of zodra er geen enkele online route open staat: dan
    blijft de PDF precies zoals hij was. ``pay_page_methods`` benoemt alleen wat
    echt kan, zodat de tekst geen iDEAL belooft dat er niet is.

    Net als in de mail leunt de bitcoin-kant op ``bitcoin_configured``
    (databasevelden) en niet op de node-ping: de PDF wordt in een cron gemaakt,
    en een platte node laat op de betaalpagina simpelweg de bitcoin-knop weg.
    """
    from orders.services.invoice_pay_page import (
        build_invoice_pay_url,
        invoice_pay_page_available,
    )
    from pricing.services import bitcoin_configured

    leeg = {
        "pay_page_url": "",
        "pay_page_methods": "",
        "pay_ideal_url": "",
        "pay_bitcoin_url": "",
    }
    if not invoice_pay_page_available(invoice):
        return leeg

    heeft_ideal = bool(invoice.payment_link_url)
    heeft_bitcoin = bitcoin_configured(invoice.tenant)
    methods = [naam for naam, aan in (("iDEAL", heeft_ideal), ("Bitcoin", heeft_bitcoin)) if aan]
    if not methods:
        return leeg

    url = build_invoice_pay_url(invoice)
    return {
        "pay_page_url": url,
        "pay_page_methods": " of ".join(methods),
        # Per methode een eigen QR op de PDF: dezelfde betaalpagina, met die
        # methode vooraan (shop/views/invoice_pay.py leest ``methode``).
        "pay_ideal_url": f"{url}?methode=ideal" if heeft_ideal else "",
        "pay_bitcoin_url": f"{url}?methode=bitcoin" if heeft_bitcoin else "",
    }


def _saldo_context(saldo: FactuurSaldo) -> dict[str, str]:
    """``al_betaald`` en ``te_betalen`` als het deels betaald is; anders leeg."""
    if not saldo.deels_betaald:
        return {}
    return {"al_betaald": str(saldo.al_betaald), "te_betalen": str(saldo.te_betalen)}


def _build_payment_context(
    orders: list[Order], saldo: FactuurSaldo | None = None, betalingen: list[Any] | None = None
) -> dict[str, Any]:
    """Query Payment model voor betaaldata. Live data, mag muteren."""
    from payments.models import Payment

    # Succesvolle betalingen bij eerste order (bij verzamelfactuur later: alle orders).
    # Alle betaalde Payments, niet alleen de eerste: een webshop-order met een
    # bijbetaling aan de balie toont anders maar een van de twee betaalwijzen.
    order = orders[0]
    paid_payments = (
        betalingen
        if betalingen is not None
        else list(Payment.objects.filter(order=order, status="paid").order_by("paid_at", "pk"))
    )

    # Betaald is betaald als er niets meer openstaat, niet zodra er één betaling is: een
    # factuur over een bestelling die aan de balie deels betaald is, staat nog open.
    if paid_payments and (saldo is None or saldo.te_betalen <= 0):
        laatste = paid_payments[-1]
        return {
            "payment_is_paid": True,
            "payment_method_display": _betaalwijze_tekst(paid_payments),
            "payment_status_display": pgettext("betaalstatus", "Betaald"),
            "mollie_payment_id": laatste.mollie_payment_id,
            "paid_at": laatste.paid_at,
            "payment_link_url": "",  # wordt overschreven door invoice veld
        }

    # Fallback naar order.payment_method. Alleen weergave in de documenttaal (65T004):
    # betaalgedrag leest `payment_is_paid`, nooit deze labels.
    pm = (order.payment_method or "").strip()
    open_ = pgettext("betaalstatus", "Open")
    display_map = {
        "mollie": (_("Online betaling"), open_),
        "cod": (_("Contant/pin"), pgettext("betaalstatus", "Te voldoen")),
        "on_account": (_("Op rekening"), open_),
        "not_paid": (_("Nog niet betaald"), open_),
    }
    onbekend = pgettext("betaalstatus", "Onbekend")
    method_display, status_display = display_map.get(pm, (onbekend, onbekend))

    return {
        "payment_is_paid": False,
        "payment_method_display": method_display,
        "payment_status_display": status_display,
        "mollie_payment_id": None,
        "paid_at": None,
        "payment_link_url": "",
    }


# Mollie- en kassamethodes zoals een klant ze kent; onbekend valt terug op hoofdletter.
# Weergave in de documenttaal (65T006): merknamen blijven, de rest via pgettext "betaalwijze".
_METHODE_NAMEN = {
    "ideal": "iDEAL",
    "pointofsale": pgettext_lazy("betaalwijze", "Pin"),
    "pin": pgettext_lazy("betaalwijze", "Pin"),
    "contant": pgettext_lazy("betaalwijze", "Contant"),
    "creditcard": gettext_lazy("Creditcard"),
    "bancontact": "Bancontact",
    "directdebit": pgettext_lazy("betaalwijze", "Incasso"),
    "bitcoin": "Bitcoin",
}


def _betaalwijze_tekst(payments: list[Any]) -> str:
    """Eén betaling: alleen de methode. Meer: elke methode met haar bedrag."""

    def naam(payment: Any) -> str:
        methode = (payment.method or "").strip().lower()
        bekend = _METHODE_NAMEN.get(methode)
        if bekend is not None:
            return str(bekend)
        return methode.capitalize() or pgettext("betaalwijze", "Online")

    if len(payments) == 1:
        return naam(payments[0])
    delen = [f"{naam(p)} € {f'{p.amount:.2f}'.replace('.', ',')}" for p in payments]
    return " + ".join(delen)


def _aanvulling_op_nummer(invoice: Invoice) -> str:
    """Nummer van de factuur waarop dit een aanvulling is, anders leeg."""
    origineel = invoice.aanvulling_op if invoice.aanvulling_op_id else None
    return origineel.invoice_number if origineel is not None else ""


def _eigen_betalingen(invoice: Invoice) -> list[Any] | None:
    """Voor een aanvulling alleen haar eigen betalingen (koude blik LAAG 4); anders ``None``."""
    if invoice.aanvulling_op_id is None:
        return None
    from orders.services.factuur_orders import toegerekende_betalingen

    eigen = list(invoice.payments.filter(status="paid"))
    return sorted(
        [*toegerekende_betalingen(invoice), *eigen],
        key=lambda p: (p.paid_at.timestamp() if p.paid_at else float("inf"), p.pk),
    )

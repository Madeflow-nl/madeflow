"""CSV boekhoudexport in Compad/SnelStart journaalformaat.

Genereert twee CSV-bestanden:
1. Journaal: debet/credit boekingsregels per factuur
2. Debiteuren: klantgegevens

Encoding: ISO-8859-1 (SnelStart vereiste). Separator: semicolon.
"""

from __future__ import annotations

import io
from datetime import date
from decimal import Decimal
from typing import Any

from django.db.models import QuerySet

from core.csv_veilig import veilige_writer
from core.models import Tenant
from orders.models import AccountingConfig, DailyRevenue, Invoice

TWO_PLACES = Decimal("0.01")

# Default grootboeknummers (standaard SnelStart)
DEFAULT_EXPORT_SETTINGS: dict[str, str] = {
    "dagboek": "1300",
    "grootboek_debiteuren": "1300",
    "grootboek_btw_laag": "1601",
    "grootboek_btw_hoog": "1602",
    "grootboek_btw_nul": "1606",
    "grootboek_omzet_default": "8000",
}


def _get_export_settings(tenant: Tenant) -> dict[str, str]:
    """Haal export settings op uit AccountingConfig of gebruik defaults."""
    settings = dict(DEFAULT_EXPORT_SETTINGS)
    try:
        config = tenant.accounting_config
        stored = (config.credentials or {}).get("export_settings", {})
        settings.update({k: v for k, v in stored.items() if v})
    except AccountingConfig.DoesNotExist:
        pass
    return settings


def _get_btw_grootboek(rate_str: str, settings: dict[str, str]) -> str:
    """Map BTW-tarief naar grootboeknummer."""
    rate = Decimal(rate_str) if rate_str else Decimal("0")
    if rate > 1:
        rate = rate / 100
    if rate == Decimal("0"):
        return settings["grootboek_btw_nul"]
    elif rate <= Decimal("0.10"):
        return settings["grootboek_btw_laag"]
    else:
        return settings["grootboek_btw_hoog"]


def _format_date(d: Any) -> str:
    """Format date as SnelStart verwacht: ' d-mm-yyyy' (spatie voor eencijferige dag)."""
    if hasattr(d, "strftime"):
        return f"{d.day:>2d}-{d.month:02d}-{d.year}"
    return str(d)


def _format_amount(amount: Decimal) -> str:
    """Format bedrag als string met punt-decimaal."""
    return str(amount.quantize(TWO_PLACES))


def _get_customer_id(invoice: Invoice) -> str:
    """Haal klant-ID op uit de eerste gekoppelde order."""
    from orders.services.factuur_orders import factuur_orders

    orders = factuur_orders(invoice)
    first_order = orders[0] if orders else None
    if first_order and first_order.customer_id:
        return str(first_order.customer_id)
    return ""


def _get_customer_name(invoice: Invoice) -> str:
    """Haal klantnaam op uit recipient_snapshot."""
    snap = invoice.recipient_snapshot or {}
    return str(snap.get("company_name") or snap.get("name") or snap.get("person") or "")


def _get_ledger_for_line(line: dict[str, Any], tenant: Tenant, default: str) -> str:
    """Haal grootboeknummer op voor een line item via ProductCategory.ledger_category.

    Primair lookup via product_id (betrouwbaar na hernoemen).
    Fallback op product_name voor bestaande facturen zonder product_id.
    """
    from products.models import Product

    # Primair: lookup via product_id
    product_id = line.get("product_id")
    if product_id:
        product = (
            Product.objects.filter(pk=product_id, tenant=tenant)
            .prefetch_related("categories")
            .first()
        )
        if product:
            for cat in product.categories.order_by("id"):
                if cat.ledger_category:
                    return str(cat.ledger_category)
            return default

    # Fallback: lookup via product_name (bestaande facturen zonder product_id)
    product_name = line.get("product_name", "")
    if not product_name:
        return default

    product = (
        Product.objects.filter(tenant=tenant, name=product_name)
        .prefetch_related("categories")
        .first()
    )
    if product:
        for cat in product.categories.all():
            if cat.ledger_category:
                return str(cat.ledger_category)
    return default


def generate_journal_csv(tenant: Tenant, invoices: QuerySet[Invoice]) -> bytes:
    """Genereer journaal CSV in Compad/SnelStart formaat.

    Per factuur:
    - Regel 0: Debet debiteuren (totaal incl BTW)
    - Regel 1+: Credit omzetrekening per line item (excl BTW)
    - Laatste regels: Credit BTW-rekening per tarief

    Returns CSV als bytes in ISO-8859-1 encoding.
    """
    settings = _get_export_settings(tenant)
    dagboek = settings["dagboek"]
    gb_debiteuren = settings["grootboek_debiteuren"]
    gb_omzet_default = settings["grootboek_omzet_default"]

    output = io.StringIO()
    writer = veilige_writer(output, delimiter=";", lineterminator="\n")

    # Header
    writer.writerow(
        [
            "Dagboek",
            "Boekingcode",
            "Volgnummer",
            "Datum",
            "Boekstuk",
            "Omschrijving",
            "Grootboeknummer",
            "Relatienummer",
            "Factuurnummer",
            "Debet",
            "Credit",
        ]
    )

    for invoice in invoices.prefetch_related("orders__customer"):
        inv_nr = invoice.invoice_number
        datum = _format_date(invoice.invoice_date)
        customer_id = _get_customer_id(invoice)
        customer_name = _get_customer_name(invoice)
        omschrijving = f"{inv_nr} - {customer_name}"

        total_incl = invoice.total_incl_vat
        is_credit = invoice.is_credit_note

        # Bij creditfactuur: debet/credit omdraaien
        if is_credit:
            total_incl = abs(total_incl)

        volgnr = 0

        # Regel 0: Debet debiteuren (totaal incl BTW)
        if is_credit:
            writer.writerow(
                [
                    dagboek,
                    inv_nr,
                    volgnr,
                    datum,
                    "",
                    omschrijving,
                    gb_debiteuren,
                    customer_id,
                    inv_nr,
                    "",
                    _format_amount(total_incl),
                ]
            )
        else:
            writer.writerow(
                [
                    dagboek,
                    inv_nr,
                    volgnr,
                    datum,
                    "",
                    omschrijving,
                    gb_debiteuren,
                    customer_id,
                    inv_nr,
                    _format_amount(total_incl),
                    "",
                ]
            )

        # Credit regels: omzet per line item
        line_items = invoice.line_items or []
        for line in line_items:
            if line.get("type") == "order_header":
                continue
            volgnr += 1
            line_total = Decimal(str(line.get("line_total", "0")))
            if line_total == 0:
                continue
            gb = _get_ledger_for_line(line, tenant, gb_omzet_default)

            if is_credit:
                writer.writerow(
                    [
                        dagboek,
                        inv_nr,
                        volgnr,
                        datum,
                        "",
                        omschrijving,
                        gb,
                        customer_id,
                        inv_nr,
                        _format_amount(abs(line_total)),
                        "",
                    ]
                )
            else:
                writer.writerow(
                    [
                        dagboek,
                        inv_nr,
                        volgnr,
                        datum,
                        "",
                        omschrijving,
                        gb,
                        customer_id,
                        inv_nr,
                        "",
                        _format_amount(line_total),
                    ]
                )

        # BTW regels per tarief
        vat_breakdown = invoice.vat_breakdown or []
        for vat in vat_breakdown:
            vat_amount = Decimal(str(vat.get("amount", "0")))
            if vat_amount == 0:
                continue
            volgnr += 1
            rate_str = str(vat.get("rate", "0"))
            gb_btw = _get_btw_grootboek(rate_str, settings)

            if is_credit:
                writer.writerow(
                    [
                        dagboek,
                        inv_nr,
                        volgnr,
                        datum,
                        "",
                        omschrijving,
                        gb_btw,
                        customer_id,
                        inv_nr,
                        _format_amount(abs(vat_amount)),
                        "",
                    ]
                )
            else:
                writer.writerow(
                    [
                        dagboek,
                        inv_nr,
                        volgnr,
                        datum,
                        "",
                        omschrijving,
                        gb_btw,
                        customer_id,
                        inv_nr,
                        "",
                        _format_amount(vat_amount),
                    ]
                )

    csv_str = output.getvalue()
    return csv_str.encode("iso-8859-1", errors="replace")


# --- Nieuwe gecombineerde export functies ---


def generate_accounting_export(
    tenant: Tenant,
    date_from: date,
    date_to: date,
    provider: str = "snelstart",
) -> bytes:
    """Genereer boekhoudexport CSV met facturen + dagomzet + correcties.

    Provider bepaalt formaat:
    - snelstart: Compad-formaat (semicolon, ISO-8859-1)
    - exact: Exact Online formaat (komma, UTF-8)
    - moneybird: niet ondersteund (raise ValueError)
    """
    if provider == "moneybird":
        raise ValueError("Moneybird ondersteunt geen CSV-import. Gebruik de API-koppeling.")

    # On-the-fly dagomzet generatie voor ontbrekende dagen
    from orders.services.daily_revenue import generate_daily_revenue_range

    generate_daily_revenue_range(tenant, date_from, date_to)

    invoices = Invoice.objects.filter(
        tenant=tenant,
        invoice_date__range=(date_from, date_to),
        sent_at__isnull=False,
    )
    daily_revenues = DailyRevenue.objects.filter(
        tenant=tenant,
        date__range=(date_from, date_to),
    )

    if provider == "exact":
        return _generate_exact_csv(tenant, invoices, daily_revenues)
    return _generate_snelstart_combined_csv(tenant, invoices, daily_revenues)


def _generate_snelstart_combined_csv(
    tenant: Tenant,
    invoices: QuerySet[Invoice],
    daily_revenues: QuerySet[DailyRevenue],
) -> bytes:
    """SnelStart Compad-formaat: facturen + dagomzet in een bestand."""
    esettings = _get_export_settings(tenant)
    dagboek = esettings["dagboek"]
    gb_debiteuren = esettings["grootboek_debiteuren"]
    gb_omzet_default = esettings["grootboek_omzet_default"]

    buf = io.StringIO()
    writer = veilige_writer(buf, delimiter=";", lineterminator="\n")

    writer.writerow(
        [
            "Dagboek",
            "Boekingcode",
            "Volgnummer",
            "Datum",
            "Boekstuk",
            "Omschrijving",
            "Grootboeknummer",
            "Relatienummer",
            "Factuurnummer",
            "Debet",
            "Credit",
        ]
    )

    # Factuurboekingen
    for invoice in invoices.prefetch_related("orders__customer"):
        inv_nr = invoice.invoice_number
        datum = _format_date(invoice.invoice_date)
        customer_id = _get_customer_id(invoice)
        customer_name = _get_customer_name(invoice)
        omschrijving = f"{inv_nr} - {customer_name}"
        total_incl = (
            abs(invoice.total_incl_vat) if invoice.is_credit_note else invoice.total_incl_vat
        )
        is_credit = invoice.is_credit_note

        volgnr = 0
        d = _format_amount(total_incl) if not is_credit else ""
        c = _format_amount(total_incl) if is_credit else ""
        writer.writerow(
            [
                dagboek,
                inv_nr,
                volgnr,
                datum,
                "",
                omschrijving,
                gb_debiteuren,
                customer_id,
                inv_nr,
                d,
                c,
            ]
        )

        for line in invoice.line_items or []:
            if line.get("type") == "order_header":
                continue
            volgnr += 1
            lt = Decimal(str(line.get("line_total", "0")))
            if lt == 0:
                continue
            gb = _get_ledger_for_line(line, tenant, gb_omzet_default)
            d = _format_amount(abs(lt)) if is_credit else ""
            c = _format_amount(lt) if not is_credit else ""
            writer.writerow(
                [dagboek, inv_nr, volgnr, datum, "", omschrijving, gb, customer_id, inv_nr, d, c]
            )

        for vat in invoice.vat_breakdown or []:
            va = Decimal(str(vat.get("amount", "0")))
            if va == 0:
                continue
            volgnr += 1
            gb_btw = _get_btw_grootboek(str(vat.get("rate", "0")), esettings)
            d = _format_amount(abs(va)) if is_credit else ""
            c = _format_amount(va) if not is_credit else ""
            writer.writerow(
                [
                    dagboek,
                    inv_nr,
                    volgnr,
                    datum,
                    "",
                    omschrijving,
                    gb_btw,
                    customer_id,
                    inv_nr,
                    d,
                    c,
                ]
            )

    # Dagomzet-boekingen
    for dr in daily_revenues:
        export = dr.to_export_dict()
        loc_id = dr.location_id or 0
        boekingcode = f"DO{dr.date.strftime('%Y%m%d')}-{loc_id}"
        datum = _format_date(dr.date)
        omschrijving = export["description"]
        is_neg = dr.total_incl_vat < 0

        volgnr = 0
        ti = abs(dr.total_incl_vat)
        d = _format_amount(ti) if not is_neg else ""
        c = _format_amount(ti) if is_neg else ""
        writer.writerow(
            [dagboek, boekingcode, volgnr, datum, "", omschrijving, gb_debiteuren, "0", "", d, c]
        )

        for cat in export.get("category_breakdown", []):
            volgnr += 1
            excl = Decimal(str(cat.get("excl_vat", "0")))
            if excl == 0:
                continue
            gb = cat.get("ledger_category", gb_omzet_default)
            d = _format_amount(abs(excl)) if excl < 0 else ""
            c = _format_amount(abs(excl)) if excl >= 0 else ""
            writer.writerow(
                [dagboek, boekingcode, volgnr, datum, "", omschrijving, gb, "0", "", d, c]
            )

        for vat in export.get("vat_breakdown", []):
            va = Decimal(str(vat.get("amount", "0")))
            if va == 0:
                continue
            volgnr += 1
            gb_btw = _get_btw_grootboek(str(vat.get("rate", "0")), esettings)
            d = _format_amount(abs(va)) if va < 0 else ""
            c = _format_amount(abs(va)) if va >= 0 else ""
            writer.writerow(
                [dagboek, boekingcode, volgnr, datum, "", omschrijving, gb_btw, "0", "", d, c]
            )

    return buf.getvalue().encode("iso-8859-1", errors="replace")


def _generate_exact_csv(
    tenant: Tenant,
    invoices: QuerySet[Invoice],
    daily_revenues: QuerySet[DailyRevenue],
) -> bytes:
    """Exact Online CSV-formaat: kopregel + subregels, komma-gescheiden, UTF-8."""
    esettings = _get_export_settings(tenant)
    gb_debiteuren = esettings["grootboek_debiteuren"]
    gb_omzet_default = esettings["grootboek_omzet_default"]

    buf = io.StringIO()
    writer = veilige_writer(buf, delimiter=",", lineterminator="\n")

    writer.writerow(
        [
            "Dagboekcode",
            "Datum",
            "Regelnummer",
            "Grootboeknummer",
            "Omschrijving",
            "Debet",
            "Credit",
            "BTWCode",
        ]
    )

    # Factuurboekingen
    for invoice in invoices.prefetch_related("orders__customer"):
        inv_nr = invoice.invoice_number
        datum = (
            invoice.invoice_date.isoformat()
            if hasattr(invoice.invoice_date, "isoformat")
            else str(invoice.invoice_date)
        )
        customer_name = _get_customer_name(invoice)
        omschrijving = f"{inv_nr} - {customer_name}"
        total_incl = (
            abs(invoice.total_incl_vat) if invoice.is_credit_note else invoice.total_incl_vat
        )
        is_credit = invoice.is_credit_note

        regelnr = 0
        d = _format_amount(total_incl) if not is_credit else ""
        c = _format_amount(total_incl) if is_credit else ""
        writer.writerow(["VK", datum, regelnr, gb_debiteuren, omschrijving, d, c, ""])

        for line in invoice.line_items or []:
            if line.get("type") == "order_header":
                continue
            regelnr += 1
            lt = Decimal(str(line.get("line_total", "0")))
            if lt == 0:
                continue
            gb = _get_ledger_for_line(line, tenant, gb_omzet_default)
            d = _format_amount(abs(lt)) if is_credit else ""
            c = _format_amount(lt) if not is_credit else ""
            writer.writerow(["VK", datum, regelnr, gb, omschrijving, d, c, ""])

        for vat in invoice.vat_breakdown or []:
            va = Decimal(str(vat.get("amount", "0")))
            if va == 0:
                continue
            regelnr += 1
            gb_btw = _get_btw_grootboek(str(vat.get("rate", "0")), esettings)
            d = _format_amount(abs(va)) if is_credit else ""
            c = _format_amount(va) if not is_credit else ""
            writer.writerow(["VK", datum, regelnr, gb_btw, omschrijving, d, c, ""])

    # Dagomzet-boekingen
    for dr in daily_revenues:
        export = dr.to_export_dict()
        datum = dr.date.isoformat()
        omschrijving = export["description"]
        is_neg = dr.total_incl_vat < 0

        regelnr = 0
        ti = abs(dr.total_incl_vat)
        d = _format_amount(ti) if not is_neg else ""
        c = _format_amount(ti) if is_neg else ""
        writer.writerow(["MEM", datum, regelnr, gb_debiteuren, omschrijving, d, c, ""])

        for cat in export.get("category_breakdown", []):
            regelnr += 1
            excl = Decimal(str(cat.get("excl_vat", "0")))
            if excl == 0:
                continue
            gb = cat.get("ledger_category", gb_omzet_default)
            d = _format_amount(abs(excl)) if excl < 0 else ""
            c = _format_amount(abs(excl)) if excl >= 0 else ""
            writer.writerow(["MEM", datum, regelnr, gb, omschrijving, d, c, ""])

        for vat in export.get("vat_breakdown", []):
            va = Decimal(str(vat.get("amount", "0")))
            if va == 0:
                continue
            regelnr += 1
            gb_btw = _get_btw_grootboek(str(vat.get("rate", "0")), esettings)
            d = _format_amount(abs(va)) if va < 0 else ""
            c = _format_amount(abs(va)) if va >= 0 else ""
            writer.writerow(["MEM", datum, regelnr, gb_btw, omschrijving, d, c, ""])

    return buf.getvalue().encode("utf-8")


def generate_debtors_csv(tenant: Tenant, invoices: QuerySet[Invoice]) -> bytes:
    """Genereer debiteurenlijst CSV.

    Alleen klanten die voorkomen in de meegegeven facturen.
    Returns CSV als bytes in ISO-8859-1 encoding.
    """
    output = io.StringIO()
    writer = veilige_writer(output, delimiter=";", lineterminator="\n")

    writer.writerow(
        [
            "Relatiecode",
            "Naam",
            "Contactpersoon",
            "Adres",
            "Postcode",
            "Plaats",
            "Telefoon",
            "Fax",
            "Email",
        ]
    )

    seen_customers: set[str] = set()

    for invoice in invoices.prefetch_related("orders__customer"):
        snap = invoice.recipient_snapshot or {}
        customer_id = _get_customer_id(invoice)

        if not customer_id or customer_id in seen_customers:
            continue
        seen_customers.add(customer_id)

        company = str(snap.get("company_name", ""))
        person = str(snap.get("name", "") or snap.get("person", ""))
        name = company or person
        contact = person if company else ""
        email = str(snap.get("email", ""))
        phone = str(snap.get("phone", ""))

        # Address parsing from snapshot
        address = str(snap.get("address", "") or snap.get("address_line1", ""))
        postcode = str(snap.get("postcode", "") or snap.get("zip", ""))
        city = str(snap.get("city", "") or snap.get("plaats", ""))

        writer.writerow(
            [
                customer_id,
                name,
                contact,
                address,
                postcode,
                city,
                phone,
                "",
                email,
            ]
        )

    csv_str = output.getvalue()
    return csv_str.encode("iso-8859-1", errors="replace")

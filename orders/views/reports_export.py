"""Rapportage CSV-export + label/format helpers (gedeeld met KPI- en accounting-API)."""

from __future__ import annotations

import io
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.contrib.auth.decorators import login_required
from django.db.models import Case, DecimalField, OuterRef, Subquery, Sum, When
from django.db.models.functions import Coalesce
from django.http import HttpRequest, HttpResponse
from django.utils import timezone, translation
from django.utils.formats import date_format

from core.csv_veilig import veilige_writer
from core.language_policy import normalize_language
from core.mixins import role_required
from core.models import TenantStaff
from orders.models import Invoice, Order

from .reports_page import _get_date_range, _rapport_qs

TWO_PLACES = Decimal("0.01")
UTF8_BOM = b"\xef\xbb\xbf"


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def reports_export_csv(request: HttpRequest) -> HttpResponse:
    """Export the current report tab as a semicolon-separated UTF-8 CSV."""
    tenant = request.tenant  # type: ignore[attr-defined]
    tab = request.GET.get("tab", "product")
    period = request.GET.get("period", "week")
    offset = int(request.GET.get("offset", "0"))
    date_from, date_to = _get_date_range(period, offset)

    output = io.StringIO()
    writer = veilige_writer(output, delimiter=";", lineterminator="\n")

    # Header with bakery name + period
    now = timezone.localtime()
    writer.writerow(["Rapportage MadeFlow"])
    writer.writerow([f"Bakkerij: {tenant.name}"])
    werktaal = normalize_language(getattr(request, "LANGUAGE_CODE", "nl")) or "nl"
    writer.writerow(
        [f"Periode: {_fmt_datum(date_from, werktaal)} - {_fmt_datum(date_to, werktaal)}"]
    )
    writer.writerow([f"Gegenereerd: {now.strftime('%d-%m-%Y %H:%M')}"])
    writer.writerow([])

    if tab == "keuzelijst":
        _schrijf_keuzelijst(writer, tenant, request, date_from, date_to)
    elif tab == "debtors":
        writer.writerow(["Klant", "Totaal openstaand", "0-30d", "31-60d", "61-90d", "90+"])
        # Re-use debtors query logic
        today = timezone.localdate()
        d30 = today - timedelta(days=30)
        d60 = today - timedelta(days=60)
        d90 = today - timedelta(days=90)
        first_order_customer_name = Subquery(
            # tenant-unscoped: correlated subquery op tenant-gescoopte Invoice
            Order.objects.filter(invoice=OuterRef("pk"))
            .order_by("id")
            .values("customer__name")[:1]
        )
        rows = (
            Invoice.objects.filter(tenant=tenant, is_paid=False, is_credit_note=False)
            .annotate(cust_name=first_order_customer_name)
            .values("cust_name")
            .annotate(
                total=Coalesce(Sum("total_incl_vat"), Decimal("0.00")),
                bucket_0_30=Coalesce(
                    Sum(
                        Case(
                            When(invoice_date__gte=d30, then="total_incl_vat"),
                            default=Decimal("0"),
                            output_field=DecimalField(),
                        )
                    ),
                    Decimal("0.00"),
                ),
                bucket_31_60=Coalesce(
                    Sum(
                        Case(
                            When(
                                invoice_date__lt=d30, invoice_date__gte=d60, then="total_incl_vat"
                            ),
                            default=Decimal("0"),
                            output_field=DecimalField(),
                        )
                    ),
                    Decimal("0.00"),
                ),
                bucket_61_90=Coalesce(
                    Sum(
                        Case(
                            When(
                                invoice_date__lt=d60, invoice_date__gte=d90, then="total_incl_vat"
                            ),
                            default=Decimal("0"),
                            output_field=DecimalField(),
                        )
                    ),
                    Decimal("0.00"),
                ),
                bucket_90_plus=Coalesce(
                    Sum(
                        Case(
                            When(invoice_date__lt=d90, then="total_incl_vat"),
                            default=Decimal("0"),
                            output_field=DecimalField(),
                        )
                    ),
                    Decimal("0.00"),
                ),
            )
            .order_by("-total")
        )
        for r in rows:
            writer.writerow(
                [
                    r["cust_name"] or "Onbekend",
                    _fmt(r["total"]),
                    _fmt(r["bucket_0_30"]),
                    _fmt(r["bucket_31_60"]),
                    _fmt(r["bucket_61_90"]),
                    _fmt(r["bucket_90_plus"]),
                ]
            )
    else:
        qs = _rapport_qs(request, tenant, date_from, date_to)

        total_agg = qs.aggregate(
            total_revenue_excl=Coalesce(Sum("total_price"), Decimal("0.00")),
            total_revenue_incl=Coalesce(
                Sum("total_price") + Coalesce(Sum("total_tax"), Decimal("0.00")),
                Decimal("0.00"),
            ),
        )
        grand_total_excl = Decimal(total_agg["total_revenue_excl"])
        grand_total_incl = Decimal(total_agg["total_revenue_incl"])
        grand_total_qty = 0

        if tab == "category":
            writer.writerow(
                ["Productgroep", "Aantal", "Omzet excl BTW", "Omzet incl BTW", "% van totaal"]
            )
            rows_qs = (
                qs.values("product__categories__name")
                .annotate(
                    quantity=Sum("quantity"),
                    revenue_excl=Sum("total_price"),
                    revenue_incl=Sum("total_price") + Coalesce(Sum("total_tax"), Decimal("0.00")),
                )
                .order_by("-revenue_incl")
            )
            for r in rows_qs:
                pct = _pct(r["revenue_incl"], grand_total_incl)
                grand_total_qty += r["quantity"]
                writer.writerow(
                    [
                        r["product__categories__name"] or "Zonder groep",
                        r["quantity"],
                        _fmt(r["revenue_excl"]),
                        _fmt(r["revenue_incl"]),
                        pct,
                    ]
                )
        else:
            writer.writerow(
                [
                    "Product",
                    "Aantal",
                    "Gem. prijs",
                    "Omzet excl BTW",
                    "Omzet incl BTW",
                    "% van totaal",
                ]
            )
            rows_qs = (
                qs.values("product__id", "product__name")
                .annotate(
                    quantity=Sum("quantity"),
                    revenue_excl=Sum("total_price"),
                    revenue_incl=Sum("total_price") + Coalesce(Sum("total_tax"), Decimal("0.00")),
                )
                .order_by("-revenue_incl")
            )
            for r in rows_qs:
                pct = _pct(r["revenue_incl"], grand_total_incl)
                qty = r["quantity"]
                grand_total_qty += qty
                avg_price = _fmt(Decimal(r["revenue_excl"]) / qty) if qty else "-"
                writer.writerow(
                    [
                        r["product__name"],
                        qty,
                        avg_price,
                        _fmt(r["revenue_excl"]),
                        _fmt(r["revenue_incl"]),
                        pct,
                    ]
                )

        # Totaal row
        writer.writerow(
            ["Totaal", grand_total_qty, "", _fmt(grand_total_excl), _fmt(grand_total_incl), "100%"]
            if tab == "product"
            else ["Totaal", grand_total_qty, _fmt(grand_total_excl), _fmt(grand_total_incl), "100%"]
        )

        # BTW samenvatting
        vat_rows = list(
            qs.values("tax_rate")
            .annotate(
                base=Coalesce(Sum("total_price"), Decimal("0.00")),
                amount=Coalesce(Sum("total_tax"), Decimal("0.00")),
            )
            .order_by("-amount")
        )
        writer.writerow([])
        writer.writerow(["BTW-overzicht"])
        writer.writerow(["Tarief", "Omzet excl BTW", "BTW bedrag"])
        total_vat_base = Decimal("0.00")
        total_vat_amount = Decimal("0.00")
        for vr in vat_rows:
            rate = vr["tax_rate"]
            base = Decimal(vr["base"])
            amount = Decimal(vr["amount"])
            total_vat_base += base
            total_vat_amount += amount
            label = _vat_label(rate)
            writer.writerow([label, _fmt(base), _fmt(amount)])
        writer.writerow(["Totaal", _fmt(total_vat_base), _fmt(total_vat_amount)])

    csv_bytes = UTF8_BOM + output.getvalue().encode("utf-8")
    filename = f"rapportage_{tab}_{date_from}_{date_to}.csv"
    response = HttpResponse(csv_bytes, content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


def _schrijf_keuzelijst(
    writer: Any, tenant: Any, request: HttpRequest, date_from: date, date_to: date
) -> None:
    """Rapport per keuzelijst als CSV (ADR-0025): keuze, aantal, som getallen, omzet per eenheid."""
    from orders.services.rapport_keuzelijst import rapport_keuzelijst
    from orders.views.reports_data_api import KeuzelijstRapportForm
    from products.models import Keuzelijst

    form = KeuzelijstRapportForm(request.GET)
    lijst_id = form.cleaned_data["lijst"] if form.is_valid() else None
    try:
        rapport = rapport_keuzelijst(tenant, lijst_id or 0, date_from, date_to)
    except (Keuzelijst.DoesNotExist, ValueError):
        writer.writerow(["Keuzelijst niet gevonden"])
        return
    writer.writerow([f"Keuzelijst: {rapport.lijst}"])
    writer.writerow(["Keuze", "Aantal", "Som getallen"])
    for rij in rapport.rijen:
        writer.writerow([rij.naam, rij.aantal, rij.getal_som])
    writer.writerow([])
    per_eenheid = rapport.omzet_per_eenheid
    writer.writerow(["Bestellingen", rapport.bestellingen])
    writer.writerow(["Som getallen", rapport.som_getallen])
    writer.writerow(["Omzet incl. btw", _fmt(rapport.omzet)])
    writer.writerow(["Omzet per eenheid", _fmt(per_eenheid) if per_eenheid is not None else ""])


def _fmt(value: Decimal | int | float) -> str:
    """Format decimal for CSV output."""
    return str(Decimal(str(value)).quantize(TWO_PLACES))


def _pct(value: Decimal | int | float, total: Decimal) -> str:
    """Calculate percentage string."""
    if total == 0:
        return "-"
    return str(((Decimal(str(value)) / total) * 100).quantize(Decimal("0.1"))) + "%"


def _normalize_tax_rate(rate: Decimal | str | None) -> Decimal:
    """Normaliseer tax_rate naar fractie (0.09, 0.21, 0)."""
    if rate is None:
        return Decimal("0")
    r = Decimal(str(rate))
    if r > 1:
        r = r / 100
    return r


def _vat_label(rate: Decimal | None) -> str:
    """Human-readable VAT label."""
    r = _normalize_tax_rate(rate)
    if r == Decimal("0"):
        return "Nultarief"
    if Decimal("0.08") <= r <= Decimal("0.10"):
        return "Laag (9%)"
    if Decimal("0.20") <= r <= Decimal("0.22"):
        return "Hoog (21%)"
    return f"{rate}"


def _fmt_datum(d: date, werktaal: str) -> str:
    """Datum als '1 maart 2026' in de werktaal van de medewerker (COMMIT_83).

    Alleen de leesbare kop; de machine-CSV voor de boekhouding houdt zijn eigen vaste
    datumnotatie (`accounting_csv_export._format_date`).
    """
    with translation.override(werktaal):
        return str(date_format(d, "j F Y"))

"""Rapportage KPI + chart-API: omzet/aantal-trends + tijd-bucket bar chart."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from django.contrib.auth.decorators import login_required
from django.db.models import Count, F, Sum
from django.db.models.functions import Coalesce, TruncDate, TruncMonth, TruncWeek
from django.http import HttpRequest, JsonResponse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import pgettext

from core.mixins import role_required
from core.models import TenantStaff
from orders.models import Invoice
from orders.services.rapportage_brutowinst import brutowinst, brutowinst_van_qs, kostprijzen
from orders.services.rapportage_periode import (
    dagveld,
    nog_niet_betaald,
    zelfde_punt,
)

from .reports_export import _normalize_tax_rate
from .reports_page import _datum, _get_date_range, _prognose_qs, _rapport_qs

TWO_PLACES = Decimal("0.01")


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def reports_kpi_api(request: HttpRequest) -> JsonResponse:
    """Return KPI data: revenue, orders, avg order, VAT, outstanding + trends.

    KPI revenue is calculated WITHOUT category grouping to avoid M2M double counting.
    Includes trend comparison with the previous period.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    period = request.GET.get("period", "week")
    offset = int(request.GET.get("offset", "0"))
    date_from, date_to = _get_date_range(period, offset)
    vandaag = timezone.localdate()

    # Omzet t/m vandaag op de gekozen dag; wat daarna al besteld is, is prognose.
    qs = _rapport_qs(request, tenant, date_from, date_to)

    revenue_agg = qs.aggregate(
        total_excl=Coalesce(Sum("total_price"), Decimal("0.00")),
        total_tax=Coalesce(Sum("total_tax"), Decimal("0.00")),
    )
    revenue_excl = Decimal(revenue_agg["total_excl"]).quantize(TWO_PLACES)
    revenue_incl = (revenue_agg["total_excl"] + revenue_agg["total_tax"]).quantize(TWO_PLACES)
    total_vat = Decimal(revenue_agg["total_tax"]).quantize(TWO_PLACES)

    # Order count (distinct orders, not orderlines)
    order_count = qs.values("order").distinct().count()
    avg_order_value = (
        (revenue_excl / order_count).quantize(TWO_PLACES) if order_count else Decimal("0.00")
    )

    # VAT breakdown per tarief
    vat_rows = list(
        qs.values("tax_rate")
        .annotate(
            base=Coalesce(Sum("total_price"), Decimal("0.00")),
            amount=Coalesce(Sum("total_tax"), Decimal("0.00")),
        )
        .order_by("-amount")
    )
    vat_breakdown = [
        {
            "rate": str(r["tax_rate"] or "0"),
            "base": str(Decimal(r["base"]).quantize(TWO_PLACES)),
            "amount": str(Decimal(r["amount"]).quantize(TWO_PLACES)),
        }
        for r in vat_rows
    ]
    vat_low = sum(
        (
            Decimal(r["amount"])
            for r in vat_rows
            if Decimal("0.08") <= _normalize_tax_rate(r["tax_rate"]) <= Decimal("0.10")
        ),
        Decimal("0.00"),
    ).quantize(TWO_PLACES)
    vat_high = sum(
        (
            Decimal(r["amount"])
            for r in vat_rows
            if Decimal("0.20") <= _normalize_tax_rate(r["tax_rate"]) <= Decimal("0.22")
        ),
        Decimal("0.00"),
    ).quantize(TWO_PLACES)

    # Previous period for trend comparison
    # Loopt deze periode nog, dan de vorige t/m hetzelfde punt (15 dec tegen t/m 15 nov),
    # anders zegt de trend halverwege de maand altijd "daling".
    prev_from, prev_to = _get_date_range(period, offset - 1)
    loopt_nog = date_from <= vandaag < date_to
    if loopt_nog:
        prev_to = zelfde_punt(date_from, vandaag, prev_from, prev_to)
    prev_qs = _rapport_qs(request, tenant, prev_from, prev_to)
    prev_agg = prev_qs.aggregate(
        total_excl=Coalesce(Sum("total_price"), Decimal("0.00")),
    )
    prev_revenue_excl = Decimal(prev_agg["total_excl"]).quantize(TWO_PLACES)
    prev_order_count = prev_qs.values("order").distinct().count()
    prev_avg_order = (
        (prev_revenue_excl / prev_order_count).quantize(TWO_PLACES)
        if prev_order_count
        else Decimal("0.00")
    )

    # Revenue trend
    if prev_revenue_excl > 0:
        trend_percent = (((revenue_excl - prev_revenue_excl) / prev_revenue_excl) * 100).quantize(
            Decimal("0.1")
        )
        trend_direction = "up" if trend_percent > 0 else "down" if trend_percent < 0 else "flat"
    else:
        trend_percent = Decimal("0.0")
        trend_direction = "flat" if revenue_excl == 0 else "up"

    # Brutowinst nu en vorige periode (grondstofkosten volgens recept, fail-closed)
    winst = brutowinst_van_qs(tenant, qs)
    prev_winst = brutowinst_van_qs(tenant, prev_qs)
    profit_trend = (
        _calc_trend(winst.winst, prev_winst.winst)
        if prev_winst.omzet_met_kostprijs > 0
        else (Decimal("0.0"), "flat")
    )

    # Order count trend
    order_trend = _calc_trend(Decimal(order_count), Decimal(prev_order_count))
    # Avg order value trend
    avg_trend = _calc_trend(avg_order_value, prev_avg_order)

    # Outstanding invoices. Creditfacturen tellen niet mee: een creditfactuur is geld
    # terug naar de klant, geen korting op wat nog betaald moet worden (gelijk aan het
    # dashboard, docs/features/creditfactuur-terugstorten.md).
    outstanding_invoices = Invoice.objects.filter(
        tenant=tenant, is_paid=False, is_credit_note=False
    )
    outstanding_agg = outstanding_invoices.aggregate(
        total=Coalesce(Sum("total_incl_vat"), Decimal("0.00")),
    )
    outstanding = Decimal(outstanding_agg["total"]).quantize(TWO_PLACES)
    invoice_count = outstanding_invoices.count()
    overdue_count = outstanding_invoices.filter(due_date__lt=timezone.localdate()).count()

    return JsonResponse(
        {
            "revenue_excl": str(revenue_excl),
            "revenue_incl": str(revenue_incl),
            "outstanding": str(outstanding),
            "date_from": date_from.isoformat(),
            "date_to": date_to.isoformat(),
            "previous_revenue_excl": str(prev_revenue_excl),
            "trend_percent": str(trend_percent),
            "trend_direction": trend_direction,
            "order_count": order_count,
            "avg_order_value": str(avg_order_value),
            "total_vat": str(total_vat),
            "vat_low": str(vat_low),
            "vat_high": str(vat_high),
            "vat_breakdown": vat_breakdown,
            "order_trend_percent": str(order_trend[0]),
            "order_trend_direction": order_trend[1],
            "avg_trend_percent": str(avg_trend[0]),
            "avg_trend_direction": avg_trend[1],
            "invoice_count": invoice_count,
            "overdue_count": overdue_count,
            # Zonder bestellingen in de vorige periode is een trend geen vergelijking ("0%").
            "has_previous": prev_order_count > 0,
            "previous_to": prev_to.isoformat(),
            "period_running": loopt_nog,
            "datum": _datum(request),
            "until": min(date_to, vandaag).isoformat(),
            # Prognose: al besteld voor na vandaag (excl. btw); en wat nog niet betaald is.
            "planned_excl": str(_prognose(request, tenant, date_to)),
            "unpaid_excl": str(nog_niet_betaald(tenant, qs).quantize(TWO_PLACES)),
            **winst.als_json(),
            "profit_trend_percent": str(profit_trend[0]),
            "profit_trend_direction": profit_trend[1],
        }
    )


def _calc_trend(current: Decimal, previous: Decimal) -> tuple[Decimal, str]:
    """Calculate trend percentage and direction."""
    if previous > 0:
        pct = (((current - previous) / previous) * 100).quantize(Decimal("0.1"))
        direction = "up" if pct > 0 else "down" if pct < 0 else "flat"
    else:
        pct = Decimal("0.0")
        direction = "flat" if current == 0 else "up"
    return pct, direction


# ---------------------------------------------------------------------------
# Chart API — revenue per time bucket for bar chart
# ---------------------------------------------------------------------------


def _day_label(weekday: int) -> str:
    """Korte weekdagnaam in de taal van de medewerker (zelfde msgids als de locatie-openingstijden)."""
    return [
        pgettext("weekdag kort", "Ma"),
        pgettext("weekdag kort", "Di"),
        pgettext("weekdag kort", "Wo"),
        pgettext("weekdag kort", "Do"),
        pgettext("weekdag kort", "Vr"),
        pgettext("weekdag kort", "Za"),
        pgettext("weekdag kort", "Zo"),
    ][weekday]


def _month_label(month: int) -> str:
    """Korte maandnaam in de taal van de medewerker."""
    return [
        "",
        pgettext("grafiekmaand", "Jan"),
        pgettext("grafiekmaand", "Feb"),
        pgettext("grafiekmaand", "Mrt"),
        pgettext("grafiekmaand", "Apr"),
        pgettext("grafiekmaand", "Mei"),
        pgettext("grafiekmaand", "Jun"),
        pgettext("grafiekmaand", "Jul"),
        pgettext("grafiekmaand", "Aug"),
        pgettext("grafiekmaand", "Sep"),
        pgettext("grafiekmaand", "Okt"),
        pgettext("grafiekmaand", "Nov"),
        pgettext("grafiekmaand", "Dec"),
    ][month]


def _format_bucket_label(dt: date | None, period: str) -> str:
    """Format a date bucket label for the chart."""
    if dt is None:
        return ""
    if period in ("week", "day"):
        return _day_label(dt.weekday())
    elif period in ("month", "quarter"):
        # ISO week number
        return _("Wk %(week)s") % {"week": dt.isocalendar()[1]}
    else:
        return _month_label(dt.month)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def reports_chart_api(request: HttpRequest) -> JsonResponse:
    """Return revenue per time bucket for the bar chart."""
    tenant = request.tenant  # type: ignore[attr-defined]
    period = request.GET.get("period", "week")
    offset = int(request.GET.get("offset", "0"))
    date_from, date_to = _get_date_range(period, offset)

    qs = _rapport_qs(request, tenant, date_from, date_to)
    veld = dagveld(_datum(request))

    truncate: F | TruncDate | TruncWeek | TruncMonth
    if period in ("week", "day"):
        # De afhaal-/bezorgdag is al een datum; afkappen kan alleen op de besteldatum (datetime).
        truncate = F(veld) if veld == "rapportdag" else TruncDate(veld)
    elif period in ("month", "quarter"):
        truncate = TruncWeek(veld)
    else:
        truncate = TruncMonth(veld)

    rows = (
        qs.annotate(bucket=truncate)
        .values("bucket")
        .annotate(
            revenue_excl=Coalesce(Sum("total_price"), Decimal("0.00")),
            order_count=Count("order", distinct=True),
        )
        .order_by("bucket")
    )

    # Brutowinst per bucket: per (bucket, product) de grondstofkosten van het recept.
    per_bucket: dict[object, list[dict[str, Any]]] = {}
    for r in (
        qs.annotate(bucket=truncate)
        .values("bucket", "product_id")
        .annotate(quantity=Sum("quantity"), revenue_excl=Sum("total_price"))
    ):
        per_bucket.setdefault(r["bucket"], []).append(r)
    kost = kostprijzen(tenant, (r["product_id"] for g in per_bucket.values() for r in g))

    # Elke bucket van de periode, ook zonder omzet: zo staat januari naast januari als de
    # grafiek de vorige periode eroverheen legt. Buckets na vandaag krijgen "future": de lijn
    # stopt daar, de as en de vorige periode lopen door. Zonder enige omzet: leeg.
    per_datum = {_bucket_date(r["bucket"]): r for r in rows}
    vandaag = timezone.localdate()
    # Al besteld voor na vandaag, per bucket: de gestippelde prognose in de grafiek.
    gepland: dict[date | None, Decimal] = {}
    prognose_qs = _prognose_qs(request, tenant, date_to)
    if prognose_qs is not None:
        for r in (
            prognose_qs.annotate(bucket=truncate)
            .values("bucket")
            .annotate(omzet=Coalesce(Sum("total_price"), Decimal("0.00")))
        ):
            gepland[_bucket_date(r["bucket"])] = r["omzet"]
    items = []
    if per_datum or gepland:
        for dag in _buckets(period, date_from, date_to):
            r = per_datum.get(dag)
            groep = per_bucket.get(r["bucket"], []) if r else []
            winst = brutowinst(groep, kost)
            items.append(
                {
                    "label": _format_bucket_label(dag, period),
                    "date": dag.isoformat(),
                    "revenue_excl": str(
                        Decimal(r["revenue_excl"] if r else 0).quantize(TWO_PLACES)
                    ),
                    "order_count": r["order_count"] if r else 0,
                    "gross_profit": str(winst.winst.quantize(TWO_PLACES)),
                    # De omzet waar de winst over gaat (met kostprijs): marge per punt.
                    "costed_revenue": str(winst.omzet_met_kostprijs.quantize(TWO_PLACES)),
                    "future": dag > vandaag,
                    "planned_excl": str(Decimal(gepland.get(dag, 0)).quantize(TWO_PLACES)),
                }
            )

    return JsonResponse({"items": items})


def _bucket_date(bucket: date | datetime | None) -> date | None:
    """De dag van een TruncDate/TruncWeek/TruncMonth-bucket (datetime of date)."""
    if isinstance(bucket, datetime):
        return timezone.localtime(bucket).date() if timezone.is_aware(bucket) else bucket.date()
    return bucket


def _buckets(period: str, start: date, eind: date) -> list[date]:
    """Alle bucketdagen van *start* t/m *eind*: dagen, maandagen of eerste van de maand."""
    if period in ("week", "day"):
        stap, dag = timedelta(days=1), start
    elif period in ("month", "quarter"):
        stap, dag = timedelta(days=7), start - timedelta(days=start.weekday())
    else:
        dagen = []
        dag = start.replace(day=1)
        while dag <= eind:
            dagen.append(dag)
            dag = date(dag.year + (dag.month == 12), dag.month % 12 + 1, 1)
        return dagen
    dagen = []
    while dag <= eind:
        dagen.append(dag)
        dag += stap
    return dagen


def _prognose(request: HttpRequest, tenant: Any, date_to: date) -> Decimal:
    """Omzet excl. btw die al besteld is voor na vandaag t/m het einde van de periode."""
    qs = _prognose_qs(request, tenant, date_to)
    if qs is None:
        return Decimal("0.00")
    totaal = qs.aggregate(t=Coalesce(Sum("total_price"), Decimal("0.00")))["t"]
    return Decimal(totaal).quantize(TWO_PLACES)

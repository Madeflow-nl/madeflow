"""
Nowcast-blend: de voorspelling scherper maken met reeds-binnengekomen voorbestellingen.

Waarheids-contract: twee dingen tegelijk, beide fail-safe.
1. **Ondergrens (floor)**: de voorspelling zakt nooit onder wat al geboekt is voor
   die dag (open orders met toekomstige ``production_date``; nooit ``completed``, dat
   is historie). Werkt ook op een normaal-dichte dag met bestellingen (dan is de
   bakkerij die dag kennelijk toch actief).
2. **Lead-time-signaal**: vergelijk het reeds-geboekte met de historische
   booking-pace (hoeveel is er N dagen vooraf normaal al geboekt). Erboven -> baseline
   omhoog, eronder -> omlaag, additief en geclampt. Geen/te dunne historie -> geen
   bijstelling, alleen de floor.

De booking-pace-curve komt uit de MadeFlow-order-historie (alle Orders zijn MadeFlow;
alleen die hebben ``order_date`` én ``production_date``). Eén globale curve voor beide
segmenten (per-segment zou te ruis-gevoelig zijn op de korte historie).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date

from django.db.models import Case, Q, Sum, Value, When
from django.utils import timezone

from core.models import Tenant
from forecasting.models import Demand
from orders.models.order_line import OrderLine

# Open orders = geplaatst maar nog niet afgerond/geannuleerd (telt als geboekt).
OPEN_STATUSES = ("pending", "processing", "ready_pickup", "ready_shipping")
MAX_LEAD_DAYS = 28  # verder vooruit boekt vrijwel niemand
MIN_CURVE_DATES = 8  # minder historische dagen -> geen lead-time-curve

# Spiegel van Customer.is_business (zie demand_build._SEGMENT_EXPR): zakelijk als
# company_name gevuld OF prijscategorie niet retail; onbekend zonder klant.
_SEGMENT_EXPR = Case(
    When(order__customer__isnull=True, then=Value(Demand.Segment.ONBEKEND)),
    When(~Q(order__customer__company_name=""), then=Value(Demand.Segment.ZAKELIJK)),
    When(
        ~Q(order__customer__price_category__slug="retail"),
        then=Value(Demand.Segment.ZAKELIJK),
    ),
    default=Value(Demand.Segment.PARTICULIER),
)


def booked_by_segment(tenant: Tenant, dates: list[date]) -> dict[tuple[date, str], float]:
    """Reeds-geboekte qty per (dag, segment) uit open orders. Tenant-gescoopt."""
    if not dates:
        return {}
    rows = (
        OrderLine.objects.filter(
            order__tenant=tenant,
            order__status__in=OPEN_STATUSES,
            order__production_date__in=dates,
        )
        .annotate(segment=_SEGMENT_EXPR)
        .values("order__production_date", "segment")
        .annotate(qty=Sum("quantity"))
    )
    return {(r["order__production_date"], r["segment"]): float(r["qty"]) for r in rows}


def booking_fraction_curve(tenant: Tenant) -> dict[int, float]:
    """Historisch aandeel dat N dagen vóór de bak-dag al geboekt was (0..MAX_LEAD)."""
    per_date: dict[date, dict[str, object]] = defaultdict(lambda: {"total": 0.0, "leads": []})
    lines = OrderLine.objects.filter(
        order__tenant=tenant,
        order__status="completed",
        order__production_date__isnull=False,
    ).values("order__production_date", "order__order_date", "quantity")
    for row in lines:
        prod = row["order__production_date"]
        if prod is None:
            continue
        # Lokale besteldag (Amsterdam), niet de opgeslagen UTC-datum: anders schuift de
        # lead-tijd een dag door de tijdzone.
        besteldag = timezone.localtime(row["order__order_date"]).date()
        lead = max(0, (prod - besteldag).days)
        bucket = per_date[prod]
        bucket["total"] = float(bucket["total"]) + row["quantity"]  # type: ignore[arg-type]
        leads: list[tuple[int, float]] = bucket["leads"]  # type: ignore[assignment]
        leads.append((lead, float(row["quantity"])))

    dates = [b for b in per_date.values() if float(b["total"]) > 0]  # type: ignore[arg-type]
    if len(dates) < MIN_CURVE_DATES:
        return {}
    return {n: _fraction_at(dates, n) for n in range(MAX_LEAD_DAYS + 1)}


def _fraction_at(dates: list[dict[str, object]], n: int) -> float:
    fracties = []
    for bucket in dates:
        total = float(bucket["total"])  # type: ignore[arg-type]
        leads: list[tuple[int, float]] = bucket["leads"]  # type: ignore[assignment]
        geboekt = sum(qty for lead, qty in leads if lead >= n)
        fracties.append(geboekt / total)
    return round(sum(fracties) / len(fracties), 4)


def apply_nowcast(qty: float, booked: float, days_ahead: int, curve: dict[int, float]) -> float:
    """Blend baseline met floor + lead-time-signaal. Nooit onder de floor, nooit < 0."""
    fraction = curve.get(days_ahead)
    if fraction is None:
        return max(qty, booked)  # geen curve/te ver vooruit -> alleen floor
    expected = fraction * qty
    adjusted = qty + (booked - expected)
    return max(booked, max(0.0, adjusted))

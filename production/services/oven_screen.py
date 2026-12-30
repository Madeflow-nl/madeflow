"""Kalenderweek- en dagselectie voor het oven-screenmanifest."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal, NotRequired, TypedDict
from uuid import uuid4
from zoneinfo import ZoneInfo

from django.db.models import Count
from django.utils import timezone

from announcements.models import Announcement
from api.serializers.oven_screen import MAX_INT32, MAX_PRODUCT_LINES, MAX_PRODUCT_NAME_BYTES
from orders.models import PickupLocation
from production.services._production import get_production_context
from production.services.order_scope import relevant_production_order_lines

if TYPE_CHECKING:
    from datetime import date

    from core.models import Tenant

OVEN_SCREEN_TIMEZONE = "Europe/Amsterdam"
_LOCAL_ZONE = ZoneInfo(OVEN_SCREEN_TIMEZONE)
MAX_RESPONSE_BYTES = 131_072


class OvenScreenPlanningUnavailable(ValueError):
    """De tenantconfiguratie levert geen eenduidig vierdaags scherm op."""


@dataclass(frozen=True, slots=True)
class OvenScreenPlanningDay:
    """Een vaste kaart met status na toepassing van tijdelijke sluitingen."""

    production_date: date
    fulfilment_date: date
    status: Literal["open", "closed"]


@dataclass(frozen=True, slots=True)
class OvenScreenWeekSelection:
    """Vier kaarten binnen een lokale, halfopen kalenderweek."""

    week_start: date
    week_end: date
    days: tuple[OvenScreenPlanningDay, ...]
    timezone: str = OVEN_SCREEN_TIMEZONE

    @property
    def production_dates(self) -> frozenset[date]:
        """Datums waarmee later werk buiten de vier kaarten detecteerbaar is."""
        return frozenset(day.production_date for day in self.days)


# Versie 1 zonder identifiers; versie 2 met het product-id per regel (ADR-0017).
SCHEMA_VERSIONS = (1, 2)


class OvenScreenProductLine(TypedDict):
    name: str
    total: int
    ordered: int
    stock: int
    product_id: NotRequired[int]  # alleen in manifest versie 2 (ADR-0017)


class OvenScreenCounts(TypedDict):
    total: int
    ordered: int
    stock: int
    order_count: int


class OvenScreenDayManifest(OvenScreenCounts):
    production_date: str
    fulfilment_date: str
    status: str
    products: list[OvenScreenProductLine]


class OvenScreenWarningManifest(OvenScreenCounts):
    code: str
    production_date: str


class OvenScreenManifest(TypedDict):
    schema_version: int
    manifest_id: str
    tenant_slug: str
    generated_at: str
    timezone: str
    week_start: str
    week_end: str
    data_state: str
    days: list[OvenScreenDayManifest]
    warnings: list[OvenScreenWarningManifest]


def _validated_open_days(value: object) -> frozenset[int]:
    if not isinstance(value, list) or not value:
        raise OvenScreenPlanningUnavailable("Oven-screenplanning is niet beschikbaar.")
    if any(type(day) is not int or day < 1 or day > 7 for day in value):
        raise OvenScreenPlanningUnavailable("Oven-screenplanning is niet beschikbaar.")
    if len(set(value)) != len(value):
        raise OvenScreenPlanningUnavailable("Oven-screenplanning is niet beschikbaar.")
    return frozenset(value)


def _local_week(now: datetime | None) -> tuple[date, date]:
    current = now or timezone.now()
    if timezone.is_naive(current):
        raise OvenScreenPlanningUnavailable("Oven-screenplanning is niet beschikbaar.")
    local_date = current.astimezone(_LOCAL_ZONE).date()
    week_start = local_date - timedelta(days=local_date.weekday())
    return week_start, week_start + timedelta(days=7)


def _regular_cards(
    locations: list[PickupLocation],
    *,
    week_start: date,
    week_end: date,
    lead_days: int,
) -> dict[date, tuple[date, set[int]]]:
    cards: dict[date, tuple[date, set[int]]] = {}
    schedules = [(location, _validated_open_days(location.open_days)) for location in locations]
    fulfilment_date = week_start + timedelta(days=lead_days)
    fulfilment_end = week_end + timedelta(days=lead_days)
    while fulfilment_date < fulfilment_end:
        production_date = fulfilment_date - timedelta(days=lead_days)
        for location, open_days in schedules:
            # Een tijdelijke locatie (extra afhaaldag, eenmalige markt) telt alleen binnen
            # haar periode; anders maakt één extra kerstdag van elke week vijf bakdagen.
            if fulfilment_date.isoweekday() in open_days and location.is_within_period(
                fulfilment_date
            ):
                _, location_ids = cards.setdefault(
                    production_date,
                    (fulfilment_date, set()),
                )
                location_ids.add(location.pk)
        fulfilment_date += timedelta(days=1)
    return cards


def _blocked_location_ids(
    *,
    tenant: Tenant,
    location_ids: frozenset[int],
    start: date,
    end: date,
) -> dict[date, set[int]]:
    closure_filter: dict[str, Any] = {
        "announcement__tenant": tenant,
        "announcement__is_active": True,
        "announcement__blocks_orders": True,
        "announcement__start_date__lte": end,
        "announcement__end_date__gte": start,
    }
    closures = list(
        Announcement.objects.filter(
            tenant=tenant,
            is_active=True,
            blocks_orders=True,
            start_date__lte=end,
            end_date__gte=start,
        )
        .only("id", "start_date", "end_date")
        .order_by("created_at")
    )
    through = Announcement.pickup_locations.through
    linked_ids: dict[int, set[int]] = {}
    for closure_id, location_id in through.objects.filter(**closure_filter).values_list(
        "announcement_id", "pickuplocation_id"
    ):
        linked_ids.setdefault(closure_id, set()).add(location_id)
    blocked: dict[date, set[int]] = {}
    for closure in closures:
        scoped_ids = linked_ids.get(closure.pk, set())
        target_ids = scoped_ids & location_ids if scoped_ids else location_ids
        day = max(start, closure.start_date)
        last = min(end, closure.end_date)
        while day <= last:
            blocked.setdefault(day, set()).update(target_ids)
            day += timedelta(days=1)
    return blocked


def select_oven_screen_week(
    *,
    tenant: Tenant | None,
    now: datetime | None = None,
) -> OvenScreenWeekSelection:
    """Bepaal exact vier vaste kaarten of faal zonder gedeeltelijk resultaat."""
    if tenant is None:
        raise OvenScreenPlanningUnavailable("Oven-screenplanning is niet beschikbaar.")
    week_start, week_end = _local_week(now)
    locations = list(
        PickupLocation.objects.for_tenant(tenant)
        .filter(is_active=True)
        .only("id", "open_days", "available_from", "available_until")
    )
    if not locations:
        raise OvenScreenPlanningUnavailable("Oven-screenplanning is niet beschikbaar.")

    cards = _regular_cards(
        locations,
        week_start=week_start,
        week_end=week_end,
        lead_days=tenant.production_lead_days,
    )
    if len(cards) != 4:
        raise OvenScreenPlanningUnavailable("Oven-screenplanning is niet beschikbaar.")

    all_location_ids = frozenset(location.pk for location in locations)
    fulfilment_dates = [fulfilment_date for fulfilment_date, _ in cards.values()]
    blocked = _blocked_location_ids(
        tenant=tenant,
        location_ids=all_location_ids,
        start=min(fulfilment_dates),
        end=max(fulfilment_dates),
    )
    days = tuple(
        OvenScreenPlanningDay(
            production_date=production_date,
            fulfilment_date=fulfilment_date,
            status="closed" if location_ids <= blocked.get(fulfilment_date, set()) else "open",
        )
        for production_date, (fulfilment_date, location_ids) in sorted(cards.items())
    )
    return OvenScreenWeekSelection(week_start=week_start, week_end=week_end, days=days)


def _order_counts(tenant: Tenant, week_start: date, week_end: date) -> dict[date, int]:
    rows = (
        relevant_production_order_lines(
            tenant=tenant,
            date_from=week_start,
            date_to=week_end - timedelta(days=1),
        )
        .values("order__production_date")
        .annotate(order_count=Count("order_id", distinct=True))
    )
    return {row["order__production_date"]: row["order_count"] for row in rows}


def _bounded_count(value: int) -> int:
    if value < 0 or value > MAX_INT32:
        raise OvenScreenPlanningUnavailable("Oven-screenmanifest overschrijdt een limiet.")
    return value


def _product_lines(
    context: Any, production_date: date, *, met_id: bool = False
) -> list[OvenScreenProductLine]:
    lines: list[OvenScreenProductLine] = []
    for category in context.categories:
        for product in category.products:
            quantities = product.per_day[production_date]
            if quantities.total == 0:
                continue
            if len(product.product_name.encode("utf-8")) > MAX_PRODUCT_NAME_BYTES:
                raise OvenScreenPlanningUnavailable("Oven-screenmanifest overschrijdt een limiet.")
            line: OvenScreenProductLine = {
                "name": product.product_name,
                "total": _bounded_count(quantities.total),
                "ordered": _bounded_count(quantities.order_qty),
                "stock": _bounded_count(quantities.stock_qty),
            }
            if met_id:
                line["product_id"] = product.product_id
            lines.append(line)
    if len(lines) > MAX_PRODUCT_LINES:
        raise OvenScreenPlanningUnavailable("Oven-screenmanifest overschrijdt een limiet.")
    return lines


def _totals_row(total: Any, order_count: int) -> OvenScreenCounts:
    return {
        "total": _bounded_count(total.total),
        "ordered": _bounded_count(total.order),
        "stock": _bounded_count(total.stock),
        "order_count": _bounded_count(order_count),
    }


def _warning_rows(
    *,
    selection: OvenScreenWeekSelection,
    context: Any,
    order_counts: dict[date, int],
) -> list[OvenScreenWarningManifest]:
    warnings: list[OvenScreenWarningManifest] = []
    selected_by_date = {day.production_date: day for day in selection.days}
    for production_date in context.days:
        total = context.day_totals[production_date]
        code: str | None = None
        if production_date not in selected_by_date and total.total > 0:
            code = "work_outside_planning"
        elif selected_by_date.get(production_date, None) is not None:
            selected = selected_by_date[production_date]
            if selected.status == "closed" and total.total > 0:
                code = "work_on_closed_day"
        if code is not None:
            warnings.append(
                {
                    "code": code,
                    "production_date": production_date.isoformat(),
                    **_totals_row(total, order_counts.get(production_date, 0)),
                }
            )
    return sorted(warnings, key=lambda row: (row["production_date"], row["code"]))


def build_oven_screen_manifest(
    *,
    tenant: Tenant,
    now: datetime | None = None,
    schema_version: int = 1,
) -> OvenScreenManifest:
    """Bouw het volledige weekmanifest binnen het vaste achtquerybudget.

    Versie 1 is de standaard en blijft ongewijzigd. Versie 2 is gelijk, met per
    productregel het product-id, zodat de wekker een afgeronde bak kan melden
    zonder op de naam te leunen (ADR-0017).
    """
    if schema_version not in SCHEMA_VERSIONS:
        raise OvenScreenPlanningUnavailable("Onbekende manifestversie.")
    generated_at = now or timezone.now()
    selection = select_oven_screen_week(tenant=tenant, now=generated_at)
    context = get_production_context(
        tenant,
        selection.week_start,
        selection.week_end - timedelta(days=1),
    )
    order_counts = _order_counts(tenant, selection.week_start, selection.week_end)
    days: list[OvenScreenDayManifest] = []
    for selected in selection.days:
        total = context.day_totals[selected.production_date]
        days.append(
            {
                "production_date": selected.production_date.isoformat(),
                "fulfilment_date": selected.fulfilment_date.isoformat(),
                "status": selected.status,
                **_totals_row(total, order_counts.get(selected.production_date, 0)),
                "products": _product_lines(
                    context, selected.production_date, met_id=schema_version == 2
                ),
            }
        )
    manifest: OvenScreenManifest = {
        "schema_version": schema_version,
        "manifest_id": str(uuid4()),
        "tenant_slug": tenant.slug,
        "generated_at": generated_at.astimezone(UTC)
        .replace(microsecond=0)
        .strftime("%Y-%m-%dT%H:%M:%SZ"),
        "timezone": OVEN_SCREEN_TIMEZONE,
        "week_start": selection.week_start.isoformat(),
        "week_end": selection.week_end.isoformat(),
        "data_state": "current",
        "days": days,
        "warnings": _warning_rows(
            selection=selection,
            context=context,
            order_counts=order_counts,
        ),
    }
    encoded = json.dumps(manifest, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(encoded) > MAX_RESPONSE_BYTES:
        raise OvenScreenPlanningUnavailable("Oven-screenmanifest overschrijdt een limiet.")
    return manifest

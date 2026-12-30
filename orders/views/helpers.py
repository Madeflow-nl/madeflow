"""Orders views — shared helper functions."""

from __future__ import annotations

from datetime import date
from typing import Any

from django.http import HttpRequest
from django.utils import timezone

from orders.models import Order
from orders.services.order_query_service import OrderFilters, OrderQueryService
from orders.utils import get_default_order_date_range


def _get_order_customer_label(order: Order) -> str:
    """
    Compute the customer label for the Orders overview (frontend dashboard).

    Priority:
    1) order.billing_company (strip) when non-empty
    2) order.billing_name (strip) when non-empty
    3) order.customer.name (strip) when available
    4) Fallback to order.billing_email (current legacy fallback)
    5) Final fallback: "-" (explicit placeholder)
    """
    # 1) Prefer denormalized billing company on Order
    billing_company = (order.billing_company or "").strip()
    if billing_company:
        return billing_company

    # 2) Then prefer denormalized billing contact name
    billing_name = (getattr(order, "billing_name", "") or "").strip()
    if billing_name:
        return billing_name

    # 3) Fallback to Customer.name when available
    customer = getattr(order, "customer", None)
    if customer is not None:
        customer_name = (getattr(customer, "name", "") or "").strip()
        if customer_name:
            return customer_name

    # 4) Preserve existing behaviour for orders without company/name:
    #    use billing_email as a last-resort identifier when present.
    billing_email = (getattr(order, "billing_email", "") or "").strip()
    if billing_email:
        return billing_email

    # 5) Explicit placeholder when nothing usable is available
    return "-"


def _build_order_queryset(
    request: HttpRequest,
    debug_filter_counts: dict[str, Any] | None = None,
    *,
    window_independent_filter: bool = False,
) -> tuple[Any, dict[str, Any], dict[str, Any]]:
    """Build and filter order queryset based on request parameters.

    ``window_independent_filter``: de caller heeft een "wacht op actie"-filter
    actief (bv. cod_ready_overdue) die per definitie naar het verleden kijkt;
    dan slaat de lijst het standaard week-venster over, net als period=all.
    """
    # Parse request parameters into OrderFilters
    today_local = timezone.localdate()
    default_start, default_end = get_default_order_date_range(today_local)

    def _parse_date(value: str | None) -> date | None:
        if not value:
            return None
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None

    raw_from = request.GET.get("from") or request.GET.get("start_date")
    raw_to = request.GET.get("to") or request.GET.get("end_date")

    def _parse_int(value: str | None) -> int | None:
        if not value:
            return None
        try:
            return int(value)
        except ValueError:
            return None

    customer_id = _parse_int(request.GET.get("customer"))
    explicit_from = _parse_date(raw_from)
    explicit_to = _parse_date(raw_to)

    # Meervoudige status/locatie uit het filterpaneel (server-side multi-select).
    # `getlist` (niet `get`) zodat ?status=cancelled&status=refunded beide landt;
    # enkelvoud ?status=X wordt een lijst-van-1. Allowlist-validatie tegen
    # Order.STATUS_CHOICES: onbekende/verzonnen statuswaarden worden stilzwijgend
    # genegeerd zodat ze de DEFAULT-status-uitsluiting niet kunnen omzeilen.
    valid_statuses = dict(Order.STATUS_CHOICES)
    statuses = [value for value in request.GET.getlist("status") if value in valid_statuses]

    location_ids: list[int] = []
    for raw_location in request.GET.getlist("pickup_location"):
        parsed_location = _parse_int(raw_location)
        if parsed_location is not None:
            location_ids.append(parsed_location)

    # Skip default date range when:
    # - filtering by specific customer (show full order history)
    # - period=all explicitly requested (user clicked "Alles")
    # - een "wacht op actie"-filter (window_independent_filter, door de caller
    #   gezet): die kijkt per definitie naar het verleden (afhaaldag voorbij),
    #   dus het standaard week-venster [vandaag..zondag] zou juist die orders
    #   verbergen. Zonder deze skip lopen de venster-onafhankelijke teller
    #   (pickup_reminder.count_for_tenant) en de gefilterde lijst uit elkaar:
    #   de balk blijft staan maar de klik toont niks.
    period_all = request.GET.get("period") == "all"
    if (
        (customer_id or period_all or window_independent_filter)
        and not explicit_from
        and not explicit_to
    ):
        start_date = None
        end_date = None
    else:
        start_date = explicit_from or default_start
        end_date = explicit_to or default_end

    filters = OrderFilters(
        pickup_date=_parse_date(request.GET.get("pickup_date")),
        start_date=start_date,
        end_date=end_date,
        pickup_location_id=location_ids[0] if len(location_ids) == 1 else None,
        pickup_location_ids=location_ids,
        customer_id=customer_id,
        status=statuses[0] if len(statuses) == 1 else None,
        statuses=statuses,
        show_all_statuses=request.GET.get("show_all", "false") == "true",
        sort_key=request.GET.get("sort"),
        sort_direction=request.GET.get("dir", "desc"),
    )

    # Use service to build queryset
    tenant = request.tenant  # type: ignore[attr-defined]
    service = OrderQueryService()
    orders, sort_info = service.build_queryset(filters, tenant=tenant)

    # Build filter_info for template (backward compatibility)
    filter_info = {
        "pickup_date_filter": filters.pickup_date.isoformat() if filters.pickup_date else None,
        "location_id": filters.pickup_location_id,
        "customer_id": filters.customer_id,
        "status_filter": filters.status,
        "show_all": filters.show_all_statuses,
        "start_date": filters.start_date,
        "end_date": filters.end_date,
    }

    return orders, filter_info, sort_info

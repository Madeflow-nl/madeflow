"""AJAX endpoints for dashboard sub-inbox sections."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from django.contrib.auth.decorators import login_required
from django.db.models import QuerySet
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from core.constants import (
    DASHBOARD_ACTION_SORT_KEYS,
    DASHBOARD_NEW_SORT_KEYS,
)
from core.mixins import role_required
from core.models import TenantStaff
from orders.models import Order

from .helpers import _get_order_customer_label
from .inbox import InboxItem, get_inbox_items


def _apply_period_filter(
    queryset: QuerySet[Order],
    period: str | None,
    last_visit_at: datetime | None = None,
) -> QuerySet[Order]:
    """
    Filter queryset by period parameter.

    Supported periods:
        - today: orders created today
        - week: orders created this week (Monday-Sunday)
        - last_visit: orders created since last_visit_at (skipped if None)
    """
    if not period:
        return queryset

    today = timezone.localdate()

    if period == "today":
        return queryset.filter(order_date__date=today)
    elif period == "week":
        monday = today - timedelta(days=today.weekday())
        return queryset.filter(order_date__date__gte=monday)
    elif period == "last_visit" and last_visit_at is not None:
        return queryset.filter(order_date__gte=last_visit_at)

    return queryset


def _apply_sort_qs(
    queryset: QuerySet[Order],
    sort_param: str | None,
    allowed_keys: dict[str, str],
    default_order: str = "-order_date",
) -> tuple[QuerySet[Order], str, str]:
    """
    Apply sort to a queryset using whitelisted sort keys.

    Returns (sorted_queryset, active_sort_key, active_sort_dir).
    """
    if not sort_param:
        return queryset.order_by(default_order), "", ""

    descending = sort_param.startswith("-")
    key = sort_param.lstrip("-")

    if key not in allowed_keys:
        return queryset.order_by(default_order), "", ""

    db_field = allowed_keys[key]
    direction = "desc" if descending else "asc"

    if descending:
        queryset = queryset.order_by(f"-{db_field}")
    else:
        queryset = queryset.order_by(db_field)

    return queryset, key, direction


def _apply_sort_list(
    items: list[InboxItem],
    sort_param: str | None,
    allowed_keys: dict[str, str],
) -> tuple[list[InboxItem], str, str]:
    """
    Apply sort to an InboxItem list using whitelisted sort keys.

    Returns (sorted_list, active_sort_key, active_sort_dir).
    """
    if not sort_param:
        return items, "", ""

    descending = sort_param.startswith("-")
    key = sort_param.lstrip("-")

    if key not in allowed_keys:
        return items, "", ""

    direction = "desc" if descending else "asc"

    def get_sort_value(item: InboxItem) -> Any:
        if key == "customer":
            return (item.order.customer.name if item.order.customer else "") or ""
        elif key == "pickup":
            return item.order.pickup_date or date.min
        elif key == "amount":
            return item.order.total or Decimal("0")
        elif key == "type":
            return item.badge_text or ""
        return ""

    return sorted(items, key=get_sort_value, reverse=descending), key, direction


def _parse_last_visit(raw: str | None) -> datetime | None:
    """Parse ISO datetime string from query param."""
    if not raw:
        return None
    return parse_datetime(raw)


# Badge text → type param mapping
_ACTION_TYPE_BADGES: dict[str, str] = {
    "inplannen": "Inplannen",
    "betaling": "Betaling open",
    "factuur": "Factuur open",
}


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
def dashboard_new_orders_partial(request: HttpRequest) -> HttpResponse:
    """Return HTML partial for the 'new orders' section."""
    period = request.GET.get("period")
    opm = request.GET.get("opm")
    sort_param = request.GET.get("sort")
    last_visit_at = _parse_last_visit(request.GET.get("last_visit"))

    tenant = request.tenant  # type: ignore[attr-defined]
    qs: Any = (
        Order.objects.for_tenant(tenant)
        .filter(is_seen=False)
        .select_related("customer", "pickup_location")
    )

    qs = _apply_period_filter(qs, period, last_visit_at=last_visit_at)

    if opm == "1":
        qs = qs.exclude(notes="").exclude(notes__isnull=True)

    qs, sort_key, sort_dir = _apply_sort_qs(qs, sort_param, DASHBOARD_NEW_SORT_KEYS)

    # Filter out whitespace-only notes for opm filter
    if opm == "1":
        orders_list = [o for o in qs if o.has_remark]
    else:
        orders_list = list(qs)

    for order in orders_list:
        order.customer_label = _get_order_customer_label(order)

    count = len(orders_list)
    remark_count = sum(1 for o in orders_list if o.has_remark)

    context: dict[str, Any] = {
        "new_orders": orders_list,
        "new_orders_count": count,
        "new_orders_with_remark": remark_count,
        "new_sort_key": sort_key,
        "new_sort_dir": sort_dir,
    }

    return render(
        request,
        "orders/partials/dashboard_section_new.html",
        context,
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
def dashboard_action_required_partial(request: HttpRequest) -> HttpResponse:
    """Return HTML partial for the 'action required' section."""
    action_type = request.GET.get("type")
    opm = request.GET.get("opm")
    sort_param = request.GET.get("sort")

    tenant = request.tenant  # type: ignore[attr-defined]
    all_items = get_inbox_items(tenant)
    action_items: list[InboxItem] = []

    for item in all_items:
        if item.badge_text == "Nieuw":
            continue
        action_items.append(item)

    # Filter by action type
    if action_type and action_type != "all":
        badge_match = _ACTION_TYPE_BADGES.get(action_type)
        if badge_match:
            action_items = [i for i in action_items if i.badge_text == badge_match]

    if opm == "1":
        action_items = [i for i in action_items if i.order.has_remark]

    # Default sort: date asc (oldest first)
    effective_sort = sort_param if sort_param else "pickup"
    action_items, sort_key, sort_dir = _apply_sort_list(
        action_items, effective_sort, DASHBOARD_ACTION_SORT_KEYS
    )

    for item in action_items:
        item.order.customer_label = _get_order_customer_label(item.order)  # type: ignore[attr-defined]

    schedule_count = sum(1 for i in action_items if i.badge_text == "Inplannen")
    payment_count = sum(1 for i in action_items if i.badge_text == "Betaling open")
    invoice_count = sum(1 for i in action_items if i.badge_text == "Factuur open")

    context: dict[str, Any] = {
        "action_items": action_items,
        "action_schedule_count": schedule_count,
        "action_payment_count": payment_count,
        "action_invoice_count": invoice_count,
        "action_sort_key": sort_key,
        "action_sort_dir": sort_dir,
    }

    return render(
        request,
        "orders/partials/dashboard_section_action.html",
        context,
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
def dashboard_contact_partial(request: HttpRequest) -> HttpResponse:
    """Return HTML partial for the 'contact/messages' section.

    Accepts ``status`` (unread/answered/all) and ``sort`` params.
    No message model exists yet — returns placeholder regardless of params.
    """
    _status = request.GET.get("status")  # accepted but unused until model exists
    _sort = request.GET.get("sort")  # accepted but unused until model exists

    context: dict[str, Any] = {
        "messages_count": 0,
    }
    return render(
        request,
        "orders/partials/dashboard_section_contact.html",
        context,
    )

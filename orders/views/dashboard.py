"""Dashboard view — KPI tiles, nieuwe orders, actie-items en productie-aantallen."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.contrib.auth.decorators import login_required
from django.db.models import Min, Sum
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render
from django.template.loader import render_to_string
from django.utils import timezone

from core.constants import DASHBOARD_ACTION_SORT_KEYS, DASHBOARD_NEW_SORT_KEYS
from core.mixins import role_required
from core.models import Tenant, TenantStaff
from orders.models import Invoice, Order, OrderLine
from orders.services.dashboard_service import get_and_update_last_visit
from orders.utils import production_relevant_q

from .helpers import _get_order_customer_label
from .inbox import InboxItem, get_inbox_items


def _get_week_range(target_date: date) -> tuple[date, date]:
    """
    Return (monday, sunday) of the week containing target_date.

    Week runs Monday (ISO weekday 1) through Sunday (ISO weekday 7).
    """
    # weekday() returns 0 for Monday, 6 for Sunday
    monday = target_date - timedelta(days=target_date.weekday())
    sunday = monday + timedelta(days=6)
    return monday, sunday


def _get_product_count(target_date: date, tenant: Tenant) -> int:
    """
    Total number of products for production on a given date.

    Sums OrderLine.quantity for production-relevant orders on that pickup_date.
    Excludes split parents to avoid double counting.
    """
    production_order_ids = (
        Order.objects.for_tenant(tenant)
        .filter(pickup_date=target_date)
        .filter(production_relevant_q())
        .exclude(is_split_parent=True)
        .values_list("pk", flat=True)
    )
    result = OrderLine.objects.filter(order_id__in=production_order_ids).aggregate(
        total=Sum("quantity")
    )
    return result["total"] or 0


def _get_revenue_for_week(week_start: date, week_end: date, tenant: Tenant) -> Decimal:
    """
    Sum of Order.total for processing orders in the given week range.

    Uses order_date (when order was placed) for revenue calculation.
    """
    result = (
        Order.objects.for_tenant(tenant)
        .filter(
            status="processing",
            order_date__date__gte=week_start,
            order_date__date__lte=week_end,
        )
        # Split parents zijn dood voor business logic — alleen audit trail.
        # Zie docs/reference/ORDER_SPLIT_INVARIANTS.md
        .exclude(is_split_parent=True)
        .aggregate(total=Sum("total"))
    )
    return result["total"] or Decimal("0.00")


def _get_order_count_for_week(week_start: date, week_end: date, tenant: Tenant) -> int:
    """Count of orders in the given week range (by order_date)."""
    count: int = (
        Order.objects.for_tenant(tenant)
        .filter(
            order_date__date__gte=week_start,
            order_date__date__lte=week_end,
        )
        # Split parents zijn dood voor business logic — alleen audit trail.
        # Zie docs/reference/ORDER_SPLIT_INVARIANTS.md
        .exclude(is_split_parent=True)
        .count()
    )
    return count


def _get_order_count_for_date(target_date: date, tenant: Tenant) -> int:
    """Count of orders with pickup_date on target_date."""
    # Split parents zijn dood voor business logic — alleen audit trail.
    # Zie docs/reference/ORDER_SPLIT_INVARIANTS.md
    count: int = (
        Order.objects.for_tenant(tenant)
        .filter(pickup_date=target_date)
        .exclude(is_split_parent=True)
        .count()
    )
    return count


def _get_outstanding_data(tenant: Tenant) -> dict[str, Any]:
    """
    Get outstanding amounts and counts based on Invoice records.

    Creditfacturen tellen niet mee: een creditfactuur is geld terug naar de
    klant, de originele factuur wordt gewoon volledig betaald.

    Returns:
        dict with:
            - amount: Decimal total outstanding (alleen gewone facturen)
            - invoices: int count of unpaid non-credit invoices
            - overdue: int count of unpaid overdue non-credit invoices
            - oldest_days: int | None days since oldest unpaid invoice
    """
    today = timezone.localdate()
    # Een creditfactuur is geld terug naar de klant, geen korting op wat de klant
    # nog moet betalen (docs/features/creditfactuur-terugstorten.md).
    unpaid = Invoice.objects.filter(tenant=tenant, is_paid=False, is_credit_note=False)

    agg = unpaid.aggregate(
        total=Sum("total_incl_vat"),
        oldest=Min("invoice_date"),
    )
    total_amount = agg["total"] or Decimal("0.00")

    invoice_count: int = unpaid.count()
    overdue_count: int = unpaid.filter(due_date__lt=today).count()

    oldest_days: int | None = None
    oldest_date = agg["oldest"]
    if oldest_date:
        oldest_days = (today - oldest_date).days

    return {
        "amount": total_amount,
        "invoices": invoice_count,
        "overdue": overdue_count,
        "oldest_days": oldest_days,
    }


def _get_action_items(tenant: Tenant) -> tuple[list[InboxItem], int, int, int]:
    """
    Get action items (excluding new orders).

    Returns:
        Tuple of:
            - list of InboxItem (inplannen, betaling, factuur only)
            - schedule_count: int
            - payment_count: int
            - invoice_count: int
    """
    all_items = get_inbox_items(tenant)

    # Filter out "Nieuw" items - those are new orders, not action items
    action_items: list[InboxItem] = []
    schedule_count = 0
    payment_count = 0
    invoice_count = 0

    for item in all_items:
        if item.badge_text == "Nieuw":
            # Skip new orders - they go in section 1
            continue
        action_items.append(item)
        if item.badge_text == "Inplannen":
            schedule_count += 1
        elif item.badge_text == "Betaling open":
            payment_count += 1
        elif item.badge_text == "Factuur open":
            invoice_count += 1

    return action_items, schedule_count, payment_count, invoice_count


def _apply_sort(
    queryset: Any,
    sort_key: str | None,
    sort_dir: str | None,
    allowed_keys: dict[str, str],
    default_order: str = "-order_date",
) -> tuple[Any, str, str]:
    """
    Apply sorting to a queryset based on sort parameters.

    Returns tuple of (sorted_queryset, active_sort_key, active_sort_dir).
    """
    if not sort_key or sort_key not in allowed_keys:
        return queryset.order_by(default_order), "", ""

    db_field = allowed_keys[sort_key]
    direction = sort_dir if sort_dir in ("asc", "desc") else "asc"

    if direction == "desc":
        queryset = queryset.order_by(f"-{db_field}")
    else:
        queryset = queryset.order_by(db_field)

    return queryset, sort_key, direction


def get_dashboard_context(
    tenant: Tenant,
    sort_new: str | None = None,
    sort_new_dir: str | None = None,
    sort_action: str | None = None,
    sort_action_dir: str | None = None,
) -> dict[str, Any]:
    """
    Build all dashboard context data.

    Returns dict with all tile data, section data, and counts.
    """
    today = timezone.localdate()
    tomorrow = today + timedelta(days=1)

    # Week ranges
    this_week_start, this_week_end = _get_week_range(today)
    last_week_start, last_week_end = _get_week_range(today - timedelta(days=7))

    # Tile data: Revenue
    revenue_this_week = _get_revenue_for_week(this_week_start, this_week_end, tenant)
    revenue_last_week = _get_revenue_for_week(last_week_start, last_week_end, tenant)

    # Tile data: Outstanding
    outstanding = _get_outstanding_data(tenant)

    # Tile data: Order counts
    orders_this_week = _get_order_count_for_week(this_week_start, this_week_end, tenant)
    orders_last_week = _get_order_count_for_week(last_week_start, last_week_end, tenant)
    orders_today = _get_order_count_for_date(today, tenant)
    orders_tomorrow = _get_order_count_for_date(tomorrow, tenant)

    # Tile data: Product counts (production)
    products_today = _get_product_count(today, tenant)
    products_tomorrow = _get_product_count(tomorrow, tenant)

    # Section 1: New orders (with optional sorting)
    new_orders = (
        Order.objects.for_tenant(tenant)
        .filter(is_seen=False)
        .select_related("customer", "pickup_location")
    )
    new_orders, new_sort_key, new_sort_dir = _apply_sort(
        new_orders, sort_new, sort_new_dir, DASHBOARD_NEW_SORT_KEYS, default_order="-order_date"
    )
    new_orders_count = new_orders.count()
    new_orders_with_remark = new_orders.exclude(notes="").exclude(notes__isnull=True).count()
    # Extra filter: notes that are only whitespace should not count
    # This is tricky in SQL, so we do a more accurate count
    new_orders_with_remark = sum(1 for o in new_orders if o.has_remark)

    # Compute customer labels (same as order_list)
    for order in new_orders:
        order.customer_label = _get_order_customer_label(order)

    # Section 2: Action items (with optional sorting)
    action_items, action_schedule_count, action_payment_count, action_invoice_count = (
        _get_action_items(tenant)
    )
    # Compute customer labels for action items
    for item in action_items:
        item.order.customer_label = _get_order_customer_label(item.order)  # type: ignore[attr-defined]

    # Sort action items if requested
    action_sort_key = ""
    action_sort_dir = ""
    if sort_action and sort_action in DASHBOARD_ACTION_SORT_KEYS:
        action_sort_key = sort_action
        action_sort_dir = sort_action_dir if sort_action_dir in ("asc", "desc") else "asc"
        reverse = action_sort_dir == "desc"

        def get_sort_value(item: InboxItem) -> Any:
            if sort_action == "customer":
                return (item.order.customer.name if item.order.customer else "") or ""
            elif sort_action == "pickup":
                return item.order.pickup_date or date.min
            elif sort_action == "amount":
                return item.order.total or Decimal("0")
            return ""

        action_items = sorted(action_items, key=get_sort_value, reverse=reverse)

    # Section 3: Messages (placeholder)
    messages_count = 0

    return {
        # Tile data
        "revenue_this_week": revenue_this_week,
        "revenue_last_week": revenue_last_week,
        "outstanding_amount": outstanding["amount"],
        "outstanding_invoices": outstanding["invoices"],
        "outstanding_overdue": outstanding["overdue"],
        "outstanding_oldest_days": outstanding["oldest_days"],
        "orders_this_week": orders_this_week,
        "orders_last_week": orders_last_week,
        "orders_diff": orders_this_week - orders_last_week,
        "orders_today": orders_today,
        "orders_tomorrow": orders_tomorrow,
        "products_today": products_today,
        "products_tomorrow": products_tomorrow,
        # Section 1: New orders
        "new_orders": new_orders,
        "new_orders_count": new_orders_count,
        "new_orders_with_remark": new_orders_with_remark,
        "new_sort_key": new_sort_key,
        "new_sort_dir": new_sort_dir,
        # Section 2: Action items
        "action_items": action_items,
        "action_schedule_count": action_schedule_count,
        "action_payment_count": action_payment_count,
        "action_invoice_count": action_invoice_count,
        "action_sort_key": action_sort_key,
        "action_sort_dir": action_sort_dir,
        # Section 3: Messages
        "messages_count": messages_count,
    }


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
def dashboard(request: HttpRequest) -> HttpResponse:
    """Dashboard view — KPI tiles, nieuwe orders, actie-items."""
    # Parse sort parameters
    sort_new = request.GET.get("sort_new")
    sort_new_dir = request.GET.get("dir_new")
    sort_action = request.GET.get("sort_action")
    sort_action_dir = request.GET.get("dir_action")

    tenant = request.tenant  # type: ignore[attr-defined]
    context = get_dashboard_context(
        tenant=tenant,
        sort_new=sort_new,
        sort_new_dir=sort_new_dir,
        sort_action=sort_action,
        sort_action_dir=sort_action_dir,
    )

    # Track dashboard visit (read-then-update)
    last_visit_at = get_and_update_last_visit(request.user, tenant)  # type: ignore[arg-type]
    context["last_visit_at"] = last_visit_at.isoformat() if last_visit_at else ""

    # AJAX: return partial HTML for a specific section
    section = request.GET.get("section")
    if request.headers.get("X-Requested-With") == "XMLHttpRequest" and section:
        html: str = ""
        if section == "new":
            html = render_to_string(
                "orders/partials/dashboard_section_new.html",
                context,
                request=request,
            )
        elif section == "action":
            html = render_to_string(
                "orders/partials/dashboard_section_action.html",
                context,
                request=request,
            )
        return JsonResponse({"html": html})

    return render(request, "orders/dashboard.html", context)

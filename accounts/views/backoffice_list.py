"""Backoffice account-listing views: account_list page + JSON API + detail API."""

from __future__ import annotations

import datetime
from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.db.models import Max, Q, Sum
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.views.decorators.http import require_GET

from accounts.models import INVOICE_FREQUENCY_CHOICES, CustomerAccount
from core.constants import ACCOUNT_SORT_KEYS
from core.mixins import role_required
from core.models import TenantStaff


def _parse_date(value: str) -> datetime.date | None:
    """Parse YYYY-MM-DD string to date, return None on invalid input."""
    try:
        return datetime.date.fromisoformat(value)
    except (ValueError, TypeError):
        return None


# Factuur-open conditie (consistent met orders/views/inbox.py)
# invoice_status blijft "" na betaling: een order met een betaalde factuur staat niet open.
# Positief geformuleerd (geen ~Q over de meervoudige relatie), zodat alle voorwaarden op
# dezelfde order-rij slaan.
OUTSTANDING_ORDER_Q = (
    Q(
        customer__orders__invoice_status="open",
    )
    | Q(
        customer__orders__payment_method="on_account",
        customer__orders__invoice_status__in=["", "open", "overdue"],
    )
) & (Q(customer__orders__invoice__isnull=True) | Q(customer__orders__invoice__is_paid=False))


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def account_list(request: HttpRequest) -> HttpResponse:
    """301-redirect naar de canonieke klantenlijst met "Met webshop-login"-tab.

    Sinds COMMIT_7 leeft de account-lijst-functionaliteit op `customers:list`
    met `?tab=met-login`. Deze URL blijft permanent omleiden zodat bestaande
    bookmarks naar `/klanten/accounts/` blijven werken.
    """
    from django.http import HttpResponsePermanentRedirect
    from django.urls import reverse

    target = reverse("customers:list") + "?tab=met-login"
    return HttpResponsePermanentRedirect(target)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_GET
def account_list_api(request: HttpRequest) -> JsonResponse:
    """JSON API for the account list page (AJAX list controller)."""
    tenant = request.tenant  # type: ignore[attr-defined]

    # ── Date params (needed for annotations) ──
    start_date = _parse_date(request.GET.get("start_date", ""))
    end_date = _parse_date(request.GET.get("end_date", ""))

    date_q = Q()
    if start_date:
        date_q &= Q(customer__orders__pickup_date__gte=start_date)
    if end_date:
        date_q &= Q(customer__orders__pickup_date__lte=end_date)

    outstanding_filter = OUTSTANDING_ORDER_Q & date_q if date_q else OUTSTANDING_ORDER_Q
    last_order_filter = date_q if date_q else Q()

    # ── Base queryset with annotations ──
    base_qs = (
        CustomerAccount.objects.select_related("user", "customer__price_category")
        .filter(tenant=tenant)
        .annotate(
            outstanding_amount=Sum(
                "customer__orders__total",
                filter=outstanding_filter,
                default=Decimal("0"),
            ),
            last_order_date=Max(
                "customer__orders__pickup_date",
                filter=last_order_filter,
            ),
        )
    )

    # ── Counts (before tab/search filtering) ──
    counts_qs = CustomerAccount.objects.filter(tenant=tenant)
    counts = {
        "all": counts_qs.count(),
        "active": counts_qs.filter(is_active=True).count(),
        "inactive": counts_qs.filter(is_active=False).count(),
    }

    qs = base_qs

    # ── Tab filter ──
    tab = request.GET.get("tab")
    if tab == "active":
        qs = qs.filter(is_active=True)
    elif tab == "inactive":
        qs = qs.filter(is_active=False)

    # ── Search ──
    search = request.GET.get("search", "").strip()
    if search:
        qs = qs.filter(
            Q(customer__name__icontains=search)
            | Q(user__email__icontains=search)
            | Q(customer__email__icontains=search)
        )

    # ── Price category filter ──
    cat_id = request.GET.get("price_category", "").strip()
    if cat_id:
        try:
            qs = qs.filter(customer__price_category_id=int(cat_id))
        except (ValueError, TypeError):
            pass

    total = qs.count()

    # ── Sort ──
    sort_key = request.GET.get("sort", "customer_name")
    sort_order = request.GET.get("order", "asc")
    if sort_key not in ACCOUNT_SORT_KEYS:
        sort_key = "customer_name"
    if sort_order not in ("asc", "desc"):
        sort_order = "asc"
    db_field = ACCOUNT_SORT_KEYS[sort_key]
    order_field = f"-{db_field}" if sort_order == "desc" else db_field
    qs = qs.order_by(order_field, "id")

    # ── Pagination ──
    try:
        limit = min(int(request.GET.get("limit", 50)), 200)
    except (ValueError, TypeError):
        limit = 50
    try:
        offset = max(int(request.GET.get("offset", 0)), 0)
    except (ValueError, TypeError):
        offset = 0

    page = qs[offset : offset + limit]

    # ── Serialize ──
    frequency_display_map = dict(INVOICE_FREQUENCY_CHOICES)
    items = []
    for acc in page:
        lod = acc.last_order_date
        nid = acc.next_invoice_date
        items.append(
            {
                "id": acc.pk,
                "customer_name": acc.customer.name,
                "customer_email": acc.user.email or acc.customer.email or "",
                "customer_phone": acc.customer.phone or "",
                "customer_id": acc.customer_id,
                "price_category_name": acc.customer.price_category.name,
                "price_category_id": acc.customer.price_category_id,
                "price_category_slug": acc.customer.price_category.slug,
                "allows_on_account": acc.allows_on_account,
                "is_active": acc.is_active,
                "payment_term_days": acc.payment_term_days,
                "reminder_days": acc.reminder_days,
                "auto_send_invoice": acc.auto_send_invoice,
                "outstanding_amount": f"{acc.outstanding_amount or Decimal('0'):.2f}",
                "last_order_date": lod.isoformat() if lod else None,
                "invoice_frequency": acc.invoice_frequency,
                "invoice_frequency_display": frequency_display_map.get(
                    acc.invoice_frequency, acc.invoice_frequency
                ),
                "next_invoice_date": nid.isoformat() if nid else None,
            }
        )

    return JsonResponse({"items": items, "counts": counts, "total": total})


# Order-level outstanding Q (without customer__orders__ prefix, for direct Order queries)
_ORDER_OUTSTANDING_Q = (
    Q(invoice_status="open")
    | Q(
        payment_method="on_account",
        invoice_status__in=["", "open", "overdue"],
    )
) & ~Q(invoice__is_paid=True)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_GET
def account_detail_api(request: HttpRequest, pk: int) -> JsonResponse:
    """QuickView detail API for a single CustomerAccount."""
    tenant = request.tenant  # type: ignore[attr-defined]
    account = get_object_or_404(
        CustomerAccount.objects.select_related("user", "customer__price_category"),
        pk=pk,
        tenant=tenant,
    )
    customer = account.customer

    from orders.models import Order

    # Aggregate outstanding amount
    agg = Order.objects.filter(customer=customer, tenant=tenant).aggregate(
        outstanding_amount=Sum("total", filter=_ORDER_OUTSTANDING_Q, default=Decimal("0")),
    )

    # Last 5 orders
    recent_orders = (
        Order.objects.filter(customer=customer, tenant=tenant)
        .order_by("-pickup_date", "-order_date")
        .values("id", "order_number", "pickup_date", "status", "total")[:5]
    )
    orders_list = []
    for o in recent_orders:
        pd = o["pickup_date"]
        orders_list.append(
            {
                "id": o["id"],
                "order_number": o["order_number"],
                "date": pd.isoformat() if pd else None,
                "status": o["status"],
                "total": f"{o['total'] or 0:.2f}",
            }
        )

    return JsonResponse(
        {
            "id": account.pk,
            "customer_id": customer.pk,
            "customer_name": customer.name,
            "customer_email": account.user.email or customer.email or "",
            "customer_phone": customer.phone or "",
            "price_category_name": account.customer.price_category.name,
            "allows_on_account": account.allows_on_account,
            "is_active": account.is_active,
            "payment_term_days": account.payment_term_days,
            "auto_send_invoice": account.auto_send_invoice,
            "reminder_days": account.reminder_days,
            "outstanding_amount": f"{agg['outstanding_amount'] or Decimal('0'):.2f}",
            "recent_orders": orders_list,
            "customer_profile_url": reverse("customers:detail", args=[customer.pk]),
            # Legacy alias voor templates die nog niet zijn ge-update. Beide
            # wijzen naar het klantprofiel sinds COMMIT_7-8.
            "edit_url": reverse("customers:detail", args=[customer.pk]),
            "orders_url": reverse("customers:detail", args=[customer.pk]),
        }
    )

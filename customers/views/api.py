"""Customer JSON API endpoints: list, detail, set-category, delete, archive."""

from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any

from django.contrib.auth.decorators import login_required
from django.db import models
from django.db.models import Count, Exists, Max, OuterRef, Q, Subquery, Sum
from django.http import HttpRequest, JsonResponse
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST

from accounts.models import CustomerAccount
from accounts.services.override_query import deviating_fields, overrides_q
from core.constants import CUSTOMER_SORT_KEYS
from core.logging import get_logger
from core.mixins import role_required
from core.models import TenantStaff
from core.services.activity_log import log_activity
from orders.models import Order

from ..models import Address, Customer
from .list_aggregates import (
    HEAVY_SORT_KEYS,
    apply_list_filters,
    customer_list_light_queryset,
    page_heavy_values,
)

logger = get_logger(__name__)

# ── Threshold for "is_recent" flag ────────────────────────────────
_RECENT_DAYS = 14


# ── Customer list API (for list-controller.js) ────────────────────


def _customer_base_queryset(tenant: Any) -> Any:
    """Annotated Customer queryset used by the list API."""
    return (
        Customer.objects.for_tenant(tenant)
        .filter(is_system=False)
        .select_related("price_category", "customeraccount")
        .annotate(
            order_count=Count("orders"),
            last_order_date=Max("orders__order_date"),
            total_spent=Sum("orders__total"),
            price_category_sort=models.F("price_category__name"),
            has_account=Exists(
                CustomerAccount.objects.filter(customer=OuterRef("pk"), tenant=tenant)
            ),
            account_is_active=Subquery(
                CustomerAccount.objects.filter(customer=OuterRef("pk"), tenant=tenant).values(
                    "is_active"
                )[:1]
            ),
            has_override=Exists(
                CustomerAccount.objects.filter(customer=OuterRef("pk"), tenant=tenant).filter(
                    overrides_q()
                )
            ),
        )
        .with_balance(tenant)
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
def customer_list_api(request: HttpRequest) -> JsonResponse:
    """
    JSON API for the customer list page.

    Query params: tab (alle/met-login/op-rekening/gearchiveerd, default alle),
    search, sort, order, limit, offset.
    Response: { items: [...], counts: {...}, total: N }

    Twee-paden-aanpak (COMMIT_4): bij een lichte sortering worden de zware
    aggregaties (order_count/total_spent/with_balance) alleen voor de getoonde
    pagina berekend; sorteren op een zware kolom (`HEAVY_SORT_KEYS`) neemt de
    volledige route, bewust trager.
    """
    from ..forms import CustomerListFilterForm

    tenant = request.tenant  # type: ignore[attr-defined]

    # Tab whitelist via CustomerListFilterForm; onbekende waarde valt stil
    # terug op "alle" via clean_tab().
    filter_form = CustomerListFilterForm(request.GET, tenant=tenant)
    filter_form.is_valid()  # form valideert; clean_tab geeft altijd een geldige waarde
    tab = filter_form.cleaned_data.get("tab", "alle")
    alleen_afwijkend = bool(filter_form.cleaned_data.get("alleen_afwijkend"))
    price_category_id = filter_form.cleaned_data.get("price_category")
    search = request.GET.get("search", "").strip()

    light = customer_list_light_queryset(tenant)

    # Counts per tab: altijd op de lichte queryset (zelfde getallen, zonder de
    # zware orders-join/with_balance). + 1 losse archived count.
    non_archived = light.filter(is_archived=False)
    agg = non_archived.aggregate(
        alle=Count("pk"),
        met_login=Count("pk", filter=Q(has_account=True)),
        op_rekening=Count("pk", filter=Q(customeraccount__allows_on_account=True)),
    )
    archived_count = (
        Customer.objects.for_tenant(tenant).filter(is_system=False, is_archived=True).count()
    )
    counts = {
        "alle": agg["alle"],
        "met-login": agg["met_login"],
        "op-rekening": agg["op_rekening"],
        "gearchiveerd": archived_count,
    }

    # Sort-param valideren (ongeldig -> naam/asc, bestaand gedrag).
    sort_key = request.GET.get("sort", "name")
    sort_order = request.GET.get("order", "asc")
    if sort_key not in CUSTOMER_SORT_KEYS:
        sort_key = "name"
    if sort_order not in ("asc", "desc"):
        sort_order = "asc"
    db_field = CUSTOMER_SORT_KEYS[sort_key]
    order_field = f"-{db_field}" if sort_order == "desc" else db_field

    # Pad-keuze: zware sortering -> volledige queryset (pad B, zware annotaties
    # over alle rijen); anders de lichte queryset (pad A).
    use_heavy = sort_key in HEAVY_SORT_KEYS
    base = _customer_base_queryset(tenant) if use_heavy else light
    qs = apply_list_filters(
        base,
        tab=tab,
        alleen_afwijkend=alleen_afwijkend,
        price_category_id=price_category_id,
        search=search,
    )
    total = qs.count()
    qs = qs.order_by(order_field, "id")

    # Pagination
    try:
        limit = min(int(request.GET.get("limit", 50)), 200)
    except (ValueError, TypeError):
        limit = 50
    try:
        offset = max(int(request.GET.get("offset", 0)), 0)
    except (ValueError, TypeError):
        offset = 0

    page = list(qs[offset : offset + limit])
    if use_heavy:
        # Pad B: de pagina-objecten dragen de zware annotaties al.
        heavy_by_id: dict[int, Any] = {c.pk: c for c in page}
    else:
        # Pad A: zware waarden alleen voor de getoonde pagina-ids.
        heavy_by_id = page_heavy_values(tenant, [c.pk for c in page])

    recent_cutoff = date.today() - timedelta(days=_RECENT_DAYS)
    items = [_serialize_list_customer(c, heavy_by_id.get(c.pk), recent_cutoff) for c in page]

    from products.models import PriceCategory

    categories = [
        {"id": cat.pk, "name": cat.name}
        for cat in PriceCategory.objects.for_tenant(tenant).filter(is_active=True).order_by("name")
    ]

    return JsonResponse(
        {"items": items, "counts": counts, "total": total, "categories": categories}
    )


def _serialize_list_customer(c: Any, heavy: Any, recent_cutoff: date) -> dict[str, Any]:
    """Serialiseer één klant-rij voor de lijst-API.

    Lichte velden komen van ``c`` (de pagina-klant), de zware aggregaten van
    ``heavy``: bij pad B is dat ``c`` zelf, bij pad A de page_heavy_values-rij
    (of ``None`` bij een net-verwijderde klant -> nullen, geen 500). JSON-
    structuur identiek aan de oude route.
    """
    last_order: Any = getattr(heavy, "last_order_date", None)
    # last_order_date is from Max(DateTimeField) → convert to date for comparison.
    last_order_date = last_order.date() if hasattr(last_order, "date") else last_order
    # Reverse OneToOne: None bij klant zonder account (descriptor is AttributeError-subclass).
    account = getattr(c, "customeraccount", None)
    return {
        "id": c.pk,
        "name": c.name,
        "company": c.company_name or "",
        "email": c.email or "",
        "phone": c.phone or "",
        "order_count": getattr(heavy, "order_count", 0) or 0,
        "last_order_date": last_order_date.isoformat() if last_order_date else None,
        "total_spent": f"{getattr(heavy, 'total_spent', 0) or 0:.2f}",
        "is_business": c.is_business,
        "is_recent": last_order_date is not None and last_order_date >= recent_cutoff,
        "price_category_name": c.price_category.name,
        "price_category_slug": c.price_category.slug,
        "price_category_id": c.price_category_id,
        "has_account": bool(c.has_account),
        "account_is_active": c.account_is_active,
        "has_override": bool(c.has_override),
        "deviating_fields": deviating_fields(account) if account is not None else [],
        "outstanding_amount": f"{getattr(heavy, 'outstanding_amount', 0) or 0:.2f}",
        "overdue_invoice_count": getattr(heavy, "overdue_invoice_count", 0) or 0,
        "email_invalid": c.email_invalid,
        "is_archived": c.is_archived,
    }


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
@require_GET
def customer_detail_api(request: HttpRequest, customer_id: int) -> JsonResponse:
    """QuickView detail API for a single customer."""
    tenant = request.tenant  # type: ignore[attr-defined]
    customer = get_object_or_404(
        Customer.objects.for_tenant(tenant)
        .select_related("price_category")
        .prefetch_related("addresses"),
        pk=customer_id,
    )

    # Addresses
    addresses = {a.kind: a for a in customer.addresses.all()}
    billing = addresses.get(Address.KIND_BILLING)
    shipping = addresses.get(Address.KIND_SHIPPING)

    def _serialize_address(addr: Address | None) -> dict[str, str] | None:
        if addr is None:
            return None
        return {
            "company": addr.company or "",
            "address_1": addr.address_1 or "",
            "address_2": addr.address_2 or "",
            "postcode": addr.postcode or "",
            "city": addr.city or "",
            "country": addr.country or "",
        }

    # Aggregates (lightweight: two simple queries instead of _customer_base_queryset)
    agg = Order.objects.filter(customer=customer, tenant=tenant).aggregate(
        total_spent=Sum("total"),
        order_count=Count("id"),
    )

    # Last 5 orders
    recent_orders = (
        Order.objects.filter(customer=customer, tenant=tenant)
        .order_by("-order_date")
        .values("id", "order_number", "order_date", "status", "total")[:5]
    )
    orders_list = []
    for o in recent_orders:
        od = o["order_date"]
        orders_list.append(
            {
                "id": o["id"],
                "order_number": o["order_number"],
                "date": od.strftime("%Y-%m-%d") if od else None,
                "status": o["status"],
                "total": f"{o['total'] or 0:.2f}",
            }
        )

    account = CustomerAccount.objects.filter(customer=customer, tenant=tenant).first()

    return JsonResponse(
        {
            "id": customer.pk,
            "name": customer.name,
            "company": billing.company if billing else "",
            "company_name": customer.company_name or "",
            "vat_id": customer.vat_id or "",
            "kvk_number": customer.kvk_number or "",
            "email": customer.email or "",
            "phone": customer.phone or "",
            "is_business": customer.is_business,
            "total_spent": f"{agg['total_spent'] or 0:.2f}",
            "order_count": agg["order_count"] or 0,
            "billing_address": _serialize_address(billing),
            "shipping_address": _serialize_address(shipping),
            "recent_orders": orders_list,
            "has_account": account is not None,
            "account_is_active": account.is_active if account else None,
            "email_invalid": customer.email_invalid,
            "email_invalid_reason": customer.email_invalid_reason,
        }
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
@require_POST
def customer_set_category_api(request: HttpRequest, customer_id: int) -> JsonResponse:
    """Set or clear a customer's price category."""
    from products.models import PriceCategory

    tenant = request.tenant  # type: ignore[attr-defined]
    customer = get_object_or_404(Customer.objects.for_tenant(tenant), pk=customer_id)
    body = json.loads(request.body)
    category_id = body.get("price_category_id")

    if category_id is None:
        return JsonResponse({"message": "price_category_id is verplicht"}, status=400)

    category = get_object_or_404(PriceCategory.objects.for_tenant(tenant), pk=category_id)
    old_category = customer.price_category
    customer.price_category = category
    customer.save()
    log_activity(
        tenant=tenant,
        actor=request.user,
        action="customer_category_changed",
        target_type="customer",
        target_id=customer.id,
        target_label=customer.display_name,
        changes={
            "price_category": {
                "old": old_category.name if old_category else None,
                "new": category.name,
            }
        },
        request=request,
    )
    return JsonResponse(
        {"message": _("Categorie gewijzigd naar %(naam)s") % {"naam": category.name}}
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
@require_POST
def customer_delete_api(request: HttpRequest, customer_id: int) -> JsonResponse:
    """Delete a customer. Returns 409 if the customer has orders."""
    tenant = request.tenant  # type: ignore[attr-defined]
    customer = get_object_or_404(Customer.objects.for_tenant(tenant), pk=customer_id)
    order_count = customer.orders.count()
    if order_count > 0:
        # Beslispunt-log: verwijdering geweigerd omdat de klant orders heeft.
        logger.info("customer_delete_blocked", customer_id=customer_id, order_count=order_count)
        return JsonResponse(
            {
                "message": _("Klant heeft %(aantal)s bestelling(en) en kan niet verwijderd worden.")
                % {"aantal": order_count}
            },
            status=409,
        )
    display_name = customer.display_name
    customer.delete()
    log_activity(
        tenant=request.tenant,  # type: ignore[attr-defined]
        actor=request.user,
        action="customer_deleted",
        target_type="customer",
        target_id=customer_id,
        target_label=display_name,
        request=request,
    )
    return JsonResponse({"ok": True})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
@require_POST
def customer_archive_api(request: HttpRequest, customer_id: int) -> JsonResponse:
    """Toggle is_archived on a customer."""
    tenant = request.tenant  # type: ignore[attr-defined]
    customer = get_object_or_404(Customer.objects.for_tenant(tenant), pk=customer_id)
    customer.is_archived = not customer.is_archived
    customer.save(update_fields=["is_archived", "updated_at"])
    action = "customer_archived" if customer.is_archived else "customer_unarchived"
    label = _("Klant gearchiveerd") if customer.is_archived else _("Klant gedearchiveerd")
    log_activity(
        tenant=tenant,
        actor=request.user,
        action=action,
        target_type="customer",
        target_id=customer_id,
        target_label=customer.display_name,
        request=request,
    )
    return JsonResponse({"ok": True, "is_archived": customer.is_archived, "message": label})

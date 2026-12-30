"""Orders views — list views."""

from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render

from core.constants import UI_VISIBLE_STATUSES
from core.mixins import has_minimum_role, role_required
from core.models import TenantStaff
from customers.models import Customer
from integrations.services.vervoerder_koppeling import actieve_koppeling
from integrations.services.verzendstap import verstuurt_per_post
from orders.models import Order, PickupLocation


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
def order_list(request: HttpRequest) -> HttpResponse:
    """
    Order list shell view — renders the page shell with filter options.

    The actual order data is loaded client-side via the JSON API at
    /orders/api/list/ (order_list_api view).
    """
    return _render_order_list(request, start_filter="")


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
def order_list_post(request: HttpRequest) -> HttpResponse:
    """Tab Post: dezelfde lijst, standaard op het filter per post (productowner, 20 dec 2026)."""
    return _render_order_list(request, start_filter="per_post")


def _render_order_list(request: HttpRequest, *, start_filter: str) -> HttpResponse:
    # Get filter options for the dropdowns (server-rendered once)
    tenant = request.tenant  # type: ignore[attr-defined]
    locations = PickupLocation.objects.for_tenant(tenant).filter(is_active=True).order_by("name")
    customers = Customer.objects.for_tenant(tenant).order_by("name")[:100]

    # De labels uit het model (vertaalbaar); dezelfde teksten als STATUS_LABELS.
    status_labels = dict(Order.STATUS_CHOICES)
    toont_per_post = verstuurt_per_post(tenant)
    context = {
        "tenant": tenant,
        "locations": locations,
        "customers": customers,
        "status_choices": [(s, str(status_labels[s])) for s in UI_VISIBLE_STATUSES],
        # UI-gating spiegelt de view-permissies: aanmaken = kassa+, afhandelen
        # (status wijzigen, pakbon, bewerken) = medewerker+. Niet op is_staff
        # leunen — dat is alleen Django-admin-toegang, geen tenant-rol.
        "can_create_order": has_minimum_role(request, TenantStaff.ROLE_CASHIER),
        "can_handle_orders": has_minimum_role(request, TenantStaff.ROLE_EMPLOYEE),
        # Schakelaar "Per post" alleen als deze bakkerij ooit per post verstuurde.
        "toont_per_post": toont_per_post,
        "vervoerder_gekoppeld": toont_per_post and actieve_koppeling(tenant) is not None,
        "start_filter": start_filter,
    }

    return render(request, "orders/order_list.html", context)

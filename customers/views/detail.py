"""Customer detail-views: orders-overzicht, statement matrix PDF, autocomplete-search."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.clickjacking import xframe_options_sameorigin

from core.mixins import role_required
from core.models import TenantStaff
from core.phone import normalize_phone, telefoon_cijfers
from customers.services.customer_detail import get_customer_detail_context
from orders.models import Order
from orders.utils import apply_date_range_filter

from ..models import Customer


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
def customer_detail(request: HttpRequest, customer_id: int) -> HttpResponse:
    """Klantprofiel-pagina. Querysets en filter-resolving leven in de service-laag."""
    tenant = request.tenant  # type: ignore[attr-defined]
    context = get_customer_detail_context(customer_id, tenant, request.GET)
    return render(request, "customers/customer_detail.html", context)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@xframe_options_sameorigin
def customer_statement_matrix(request: HttpRequest, customer_id: int) -> HttpResponse:
    """
    Export a matrix PDF of orders vs products for a customer over a period.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    customer = get_object_or_404(Customer.objects.for_tenant(tenant), id=customer_id)

    # Base queryset
    orders: Any = (
        Order.objects.filter(customer=customer, tenant=tenant)
        .select_related("pickup_location")
        .prefetch_related("lines__product")
    )

    # Same date filter logic as customer_detail
    start_date_str = request.GET.get("start_date")
    end_date_str = request.GET.get("end_date")

    today = date.today()

    if start_date_str and end_date_str:
        try:
            start_date = date.fromisoformat(start_date_str)
            end_date = date.fromisoformat(end_date_str)
        except ValueError:
            end_date = today
            start_date = today - timedelta(days=14)
    elif start_date_str:
        try:
            start_date = date.fromisoformat(start_date_str)
            end_date = today
        except ValueError:
            end_date = today
            start_date = today - timedelta(days=14)
    elif end_date_str:
        try:
            end_date = date.fromisoformat(end_date_str)
            start_date = today - timedelta(days=14)
        except ValueError:
            end_date = today
            start_date = today - timedelta(days=14)
    else:
        end_date = today
        start_date = today - timedelta(days=14)

    orders = apply_date_range_filter(
        orders, start_date.isoformat(), end_date.isoformat(), field_name="pickup_date"
    )

    # Filter by pickup_location if provided
    location_id_str = request.GET.get("pickup_location")
    if location_id_str:
        try:
            location_id_int = int(location_id_str)
            orders = orders.filter(pickup_location_id=location_id_int)
        except ValueError:
            pass

    # Order ascending by pickup_date then order_date for chronological matrix
    orders = orders.order_by("pickup_date", "order_date", "order_number")

    from core.language_policy import resolve_interactive_language

    from ..pdfs.customer_statement_matrix import customer_statement_pdf_in_language

    # Handmatige print: de werktaal van de medewerker (COMMIT_85).
    werktaal = resolve_interactive_language(tenant, getattr(request, "LANGUAGE_CODE", "nl"))
    return customer_statement_pdf_in_language(
        customer=customer,
        orders=list(orders),
        start_date=start_date,
        end_date=end_date,
        language=werktaal,
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
def customer_search(request: HttpRequest) -> JsonResponse:
    """AJAX endpoint voor klant autocomplete.

    Cashier-niveau: de kassa-POS (modus "Nieuwe bestelling") laat een
    cashier een klant zoeken; backoffice-callers (employee+) blijven werken.
    """
    q = request.GET.get("q", "").strip()

    tenant = request.tenant  # type: ignore[attr-defined]

    if len(q) == 0:
        # Empty query: return first 10 customers (for "recent" dropdown on focus)
        customers = (
            Customer.objects.for_tenant(tenant)
            .filter(is_system=False, is_archived=False)
            .order_by("name")[:10]
        )
    elif len(q) < 2:
        return JsonResponse({"results": []})
    else:
        filters = (
            Q(name__icontains=q)
            | Q(email__icontains=q)
            | Q(phone__icontains=q)
            | Q(company_name__icontains=q)
            | Q(addresses__company__icontains=q)
        )
        base = Customer.objects.for_tenant(tenant).filter(is_system=False, is_archived=False)
        # Telefoon format-ongevoelig: rits de gangbare scheidingstekens uit het
        # opgeslagen nummer en match op het kale abonnee-nummer, zodat
        # 0612.../+3161.../00316... elkaar vinden ongeacht hoe het is opgeslagen of
        # getypt (expressie in core.phone). Alleen bij >= 3 cijfers, anders te breed.
        phone_digits = normalize_phone(q)
        if len(phone_digits) >= 3:
            base = base.annotate(_phone_digits=telefoon_cijfers("phone"))
            filters |= Q(_phone_digits__contains=phone_digits)
        customers = base.filter(filters).distinct().order_by("name")[:10]

    results = []
    for c in customers:
        company = c.company_name or ""

        # Get shipping address; fall back to billing when no separate shipping
        # record exists (the same_as_billing case: delivery address equals the
        # invoice address). Mirrors the server-side order_create helper, which
        # already falls back to billing - otherwise the order-create scherm
        # waarschuwt onterecht "Selecteer eerst een klant met bezorgadres".
        shipping_addr = c.addresses.filter(kind="shipping").first()
        if not shipping_addr:
            shipping_addr = c.addresses.filter(kind="billing").first()
        shipping_address = None
        if shipping_addr:
            shipping_address = {
                "company": shipping_addr.company or "",
                "address_1": shipping_addr.address_1 or "",
                "address_2": shipping_addr.address_2 or "",
                "postcode": shipping_addr.postcode or "",
                "city": shipping_addr.city or "",
            }

        results.append(
            {
                "id": c.id,
                "name": c.name,
                "email": c.email or "",
                "phone": c.phone or "",
                "company_name": company,
                "price_category_slug": c.effective_price_category_slug,
                "shipping_address": shipping_address,
            }
        )
    return JsonResponse({"results": results})

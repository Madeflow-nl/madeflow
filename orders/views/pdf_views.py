"""Orders views — PDF/packing slip views."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django_ratelimit.decorators import ratelimit

from branding.services_packbon import get_packbon_sort_settings
from core.logging import get_logger
from core.mixins import role_required
from core.models import TenantStaff
from orders.forms import BatchPackingSlipForm
from orders.models import Order, OrderCreatedVia
from orders.packing_slip_context import build_packing_slip_context
from orders.pdf.pdf_service import generate_batch_packing_slip_pdf, generate_packing_slip_pdf
from orders.services.pakbon_batch import apply_sort_settings, verzamel_pakbonnen
from orders.utils import get_pakbon_number

logger = get_logger(__name__)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
@xframe_options_sameorigin
def packing_slip_print_preview(request: HttpRequest, order_id: int) -> HttpResponse:
    """
    Canonical deterministic print-preview entrypoint for a single order.

    Always forces PDF output, while still allowing explicit query overrides
    like ?paper_size=A4 or ?paper_size=A5.
    """
    q = request.GET.copy()
    q["format"] = "pdf"
    request.GET = q  # type: ignore[assignment]
    return packing_slip(request, order_id)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
@ratelimit(key="user_or_ip", rate="50/h", method="GET", block=True)  # type: ignore[untyped-decorator]
@xframe_options_sameorigin
def packing_slip(request: HttpRequest, order_id: int) -> HttpResponse:
    """
    Generate a print-ready packing slip (pakbon) for a single order.

    Requires:
    - Order must have a pickup_date
    - Order must have a customer with name
    """

    requested_format = (request.GET.get("format") or request.POST.get("format") or "").lower()
    if requested_format == "html":
        from django.http import HttpResponseGone

        return HttpResponseGone("Packing slip HTML output has been removed. Use PDF.")
    tenant = request.tenant  # type: ignore[attr-defined]
    order = get_object_or_404(
        Order.objects.for_tenant(tenant).select_related("customer", "pickup_location"), id=order_id
    )

    # Split parent orders should not generate packing slips
    if order.is_split_parent:
        messages.warning(
            request,
            "Split parent orders cannot generate packing slips. Please use the child orders instead.",
        )
        return redirect("orders:detail", order_id=order_id)

    # Get order lines + apply tenant sort-settings (fail-closed naar sku/asc)
    order_lines = list(order.lines.select_related("product").all())
    sort_settings = get_packbon_sort_settings(tenant)
    order_lines, sort_label = apply_sort_settings(order_lines, sort_settings)

    # Calculate totals (incl. VAT for display on packing slip)
    total_quantity = 0
    total_amount_incl_vat = Decimal("0.00")

    for line in order_lines:
        qty = line.quantity or 0
        total_quantity += qty

        line_total_excl = line.total_price or Decimal("0.00")
        line_tax = line.total_tax or Decimal("0.00")
        line_total_incl = line_total_excl + line_tax

        if qty > 0:
            _unit_price_incl = (line_total_incl / qty).quantize(Decimal("0.01"))
        else:
            _unit_price_incl = Decimal("0.00")

        # Use model properties (which already compute incl. VAT) in the template;
        # here we just aggregate totals for the slip.
        total_amount_incl_vat += line_total_incl

    # Generate packing slip number (use order ID or WooCommerce order ID)
    pakbon_number = get_pakbon_number(order)

    # Get notes (from order notes or customer notes)
    notes = order.notes or ""

    # Build context using centralized function (ensures contract is maintained)
    context = build_packing_slip_context(
        order=order,
        order_lines=order_lines,
        pakbon_number=pakbon_number,
        pickup_date=order.fulfilment_date,
        notes=notes,
        total_quantity=total_quantity,
        total_amount=total_amount_incl_vat,
        sort_label=sort_label,
    )

    # Generate PDF output (HTML previews were removed)
    try:
        from branding.services import is_brandkit_enabled
        from branding.services_packbon import get_packbon_paper_size

        override = (request.GET.get("paper_size") or request.GET.get("paper") or "").upper().strip()
        if override in {"A4", "A5"}:
            paper_size = override
        else:
            paper_size = get_packbon_paper_size(tenant) if is_brandkit_enabled() else "A5"

        if settings.DEBUG:
            logger.info(f"PACKBON_SINGLE_PDF: order_id={order_id}, paper={paper_size}")

        return generate_packing_slip_pdf(context, paper_size=paper_size)

    except Exception:
        logger.error(f"Error generating PDF for order {order_id}", exc_info=True)
        messages.error(
            request,
            "Fout bij genereren van PDF. Probeer het opnieuw of neem contact op met de beheerder.",
        )
        return redirect("orders:detail", order_id=order_id)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
@xframe_options_sameorigin
def batch_packing_slips(request: HttpRequest) -> HttpResponse:
    """
    Generate batch packing slips for multiple selected orders.

    Requires:
    - POST request with selected_orders list, OR
    - GET request with order_ids query parameter (from admin action)
    - User must be staff/admin
    - Orders must have pickup_date and customer
    """
    # Handle both POST (from custom form) and GET (from admin action)
    batch_form_data: dict[str, Any] | None = None
    if request.method == "POST":
        batch_form = BatchPackingSlipForm(request.POST, tenant=request.tenant)  # type: ignore[attr-defined]
        if not batch_form.is_valid():
            err = batch_form.errors
            if "__all__" in err:
                messages.warning(request, str(err["__all__"][0]))
            else:
                messages.error(request, "Invalid order IDs provided.")
            return redirect("orders:list")
        batch_form_data = batch_form.cleaned_data
        order_ids: list[int] = batch_form_data["selected_orders"]
    elif request.method == "GET" and "order_ids" in request.GET:
        # Handle admin action redirect (GET params, Fase 3 scope)
        order_ids_str = request.GET.get("order_ids", "")
        selected_order_ids = [oid.strip() for oid in order_ids_str.split(",") if oid.strip()]
        if not selected_order_ids:
            messages.warning(request, "No orders selected. Please select at least one order.")
            return redirect("orders:list")
        try:
            order_ids = [int(oid) for oid in selected_order_ids]
        except (ValueError, TypeError):
            messages.error(request, "Invalid order IDs provided.")
            return redirect("orders:list")
    else:
        messages.error(request, "Invalid request method. Please select orders and try again.")
        return redirect("orders:list")

    # Fetch orders with related data
    tenant = request.tenant  # type: ignore[attr-defined]
    orders = (
        Order.objects.for_tenant(tenant)
        .select_related("customer", "pickup_location")
        .prefetch_related("lines__product")
        .filter(id__in=order_ids)
    )

    packing_slips, skipped_orders = verzamel_pakbonnen(tenant, orders)

    if not packing_slips:
        messages.error(
            request,
            "No valid orders found. All selected orders are missing required data (date or customer).",
        )
        return redirect("orders:list")

    if skipped_orders:
        messages.warning(
            request,
            f"Skipped {len(skipped_orders)} order(s) due to missing data: {', '.join(skipped_orders[:5])}"
            + (f" and {len(skipped_orders) - 5} more" if len(skipped_orders) > 5 else ""),
        )

    post_format = (batch_form_data or {}).get("format", "")
    post_action = (batch_form_data or {}).get("action", "")
    get_format = request.GET["format"] if "format" in request.GET else ""
    requested_format = (get_format or post_format or "").lower()
    if requested_format == "html":
        from django.http import HttpResponseGone

        return HttpResponseGone("Batch packing slip HTML output has been removed. Use PDF.")

    # Decide response type:
    # - Default: HTML page (tests + UI wiring expect this)
    # - Explicit: PDF when format=pdf is requested
    is_admin_action = request.method == "GET" and "order_ids" in request.GET
    wants_pdf = (
        is_admin_action
        or get_format == "pdf"
        or post_format == "pdf"
        or post_action in {"pdf", "print", "download"}
    )

    if wants_pdf:
        try:
            from branding.services import is_brandkit_enabled
            from branding.services_packbon import get_packbon_paper_size

            paper_size = get_packbon_paper_size(tenant) if is_brandkit_enabled() else "A5"

            if settings.DEBUG:
                order_ids_str = ", ".join([str(slip["order"].id) for slip in packing_slips])
                logger.info(f"PACKBON_BATCH_PDF start orders=[{order_ids_str}] paper={paper_size}")

            return generate_batch_packing_slip_pdf(packing_slips, paper_size=paper_size)

        except Exception as e:
            logger.error(
                f"Error generating batch PDF for orders {order_ids}: {str(e)}", exc_info=True
            )
            messages.error(
                request,
                f"Fout bij genereren van batch PDF: {str(e)}. Probeer het opnieuw of neem contact op met de beheerder.",
            )
            return redirect("orders:list")

    # HTML page (default)
    # (Tests + UI wiring expect this page when format != pdf)
    return render(
        request,
        "orders/batch_packing_slips.html",
        {
            "packing_slips": packing_slips,
            "total_slips": len(packing_slips),
            "skipped_orders": skipped_orders,
        },
    )


class LaadlijstDagForm(forms.Form):
    """``?datum=JJJJ-MM-DD&punt=<naam>`` voor de laadlijsten van één punt op één dag."""

    datum = forms.DateField(input_formats=["%Y-%m-%d"])
    punt = forms.CharField(max_length=200)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
@xframe_options_sameorigin
def laadlijst_dag(request: HttpRequest) -> HttpResponse:
    """Laadlijsten van één eigen verkooppunt op één dag (``?datum=JJJJ-MM-DD&punt=<naam>``).

    Alle interne bestellingen voor dat punt op die bakdag, behalve geannuleerde,
    in één pdf. Niets gevonden of een foute datum: 404.
    """
    form = LaadlijstDagForm(request.GET)
    if not form.is_valid():
        raise Http404
    tenant = request.tenant  # type: ignore[attr-defined]
    orders = (
        Order.objects.for_tenant(tenant)
        .filter(
            created_via=OrderCreatedVia.INTERN,
            pickup_location__name=form.cleaned_data["punt"],
            pickup_location__tenant=tenant,
            pickup_date=form.cleaned_data["datum"],
        )
        .exclude(status="cancelled")
        .select_related("customer", "pickup_location")
        .prefetch_related("lines__product")
        .order_by("id")
    )
    laadlijsten, _ = verzamel_pakbonnen(tenant, orders)
    if not laadlijsten:
        raise Http404
    from branding.services import is_brandkit_enabled
    from branding.services_packbon import get_packbon_paper_size

    paper_size = get_packbon_paper_size(tenant) if is_brandkit_enabled() else "A5"
    return generate_batch_packing_slip_pdf(laadlijsten, paper_size=paper_size)

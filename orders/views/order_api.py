"""Orders views — JSON API endpoints."""

from __future__ import annotations

import json
import uuid

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_http_methods
from rest_framework import status as drf_status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request as DRFRequest
from rest_framework.response import Response

from api.serializers.order_split import (
    SplitExecuteSerializer,
    SplitPreviewSerializer,
    flatten_drf_errors_for_js,
    get_split_serializer_context,
)
from core.logging import get_logger
from core.mixins import role_required
from core.models import TenantStaff
from core.models.audit_log import ActorType
from orders.models import Order, OrderLine
from orders.serializers import AddOrderLineSerializer
from orders.services.capacity_error import (
    CapacityError,
    bakker_tekst,
    capacity_problems_payload,
)
from orders.services.interne_bestelling import intern_blijft_nul
from orders.services.order_edit import OrderEditService
from orders.services.order_edit_revenue import revenue_follows_lines
from orders.services.order_split import OrderSplitService
from orders.services.remarks_edit import RemarksEditService
from pricing.services import resolve_price
from products.models import PriceCategory, Product

logger = get_logger(__name__)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
@require_http_methods(["GET"])
def api_products(request: HttpRequest) -> JsonResponse:
    """
    API endpoint to fetch products for the product selection modal.

    GET /orders/api/products/?order_id=<id>&search=<term>&page=<n>

    Uses the order's customer price category to determine:
    - Which products are visible (ProductPrice.is_available)
    - What price to show (resolve_price with category cascade)

    Returns JSON: {products: [{id, sku, name, price}], page, has_more,
                   total_pages, category_name}
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    search = request.GET.get("search", "").strip()
    page = int(request.GET.get("page", 1))
    per_page = 20

    # Bepaal prijscategorie via de order's klant
    order_id = request.GET.get("order_id")
    category: PriceCategory | None = None
    if order_id:
        try:
            order = (
                Order.objects.for_tenant(tenant)
                .select_related("customer__price_category")
                .get(pk=int(order_id))
            )
            category = order.customer.price_category
        except (Order.DoesNotExist, ValueError, AttributeError):
            pass
    if category is None:
        category = PriceCategory.objects.filter(tenant=tenant, is_default=True).first()
    if category is None:
        category = PriceCategory.objects.filter(tenant=tenant, slug="retail").first()

    # Filter producten: actief, niet gearchiveerd, heeft SKU,
    # geen varianten (parent-only), geen verzendkosten,
    # beschikbaar in de klant-categorie
    products = (
        Product.objects.for_tenant(tenant)
        .filter(
            is_active=True,
            is_archived=False,
            parent__isnull=True,
            is_shipping_fee=False,
        )
        .exclude(sku__isnull=True)
        .exclude(sku="")
    )

    # Filter op beschikbaarheid in categorie (ProductPrice.is_available)
    if category:
        products = products.filter(
            prices__category=category,
            prices__is_available=True,
        ).distinct()

    if search:
        products = products.filter(Q(sku__icontains=search) | Q(name__icontains=search))

    products = products.order_by("sku", "name")

    paginator = Paginator(products, per_page)
    page_obj = paginator.get_page(page)

    # Build product list met categorie-prijs
    product_list = []
    for product in page_obj:
        price_val = resolve_price(product, category) if category else None
        price = str(price_val) if price_val is not None else "0.00"

        product_list.append(
            {
                "id": product.id,
                "sku": product.sku or "",
                "name": product.name,
                "price": price,
            }
        )

    return JsonResponse(
        {
            "products": product_list,
            "page": page,
            "has_more": page_obj.has_next(),
            "total_pages": paginator.num_pages,
            "category_name": category.name if category else "Onbekend",
        }
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
@require_http_methods(["POST"])
def api_update_order_lines(request: HttpRequest, order_id: int) -> JsonResponse:
    """
    API endpoint to update order lines.

    POST /orders/<id>/lines/update
    Payload: {"updates": [{"line_id": int, "quantity": int, "price": decimal}]}
    Returns JSON: {success: true, operation_id: "...", lines: [...], order_total: "..."}
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    order = get_object_or_404(Order.objects.for_tenant(tenant), id=order_id)

    # Split parents mogen niet bewerkt worden — bewerk de deelbestellingen.
    # Zie docs/reference/ORDER_SPLIT_INVARIANTS.md
    if order.is_split_parent:
        return JsonResponse(
            {
                "ok": False,
                "error": "Kan orderregels van een gesplitste bestelling niet bewerken. Bewerk de deelbestellingen.",
            },
            status=400,
        )

    operation_id = str(uuid.uuid4())

    try:
        data = json.loads(request.body)
        updates = data.get("updates", [])
        request_id = data.get("request_id")
        force = bool(data.get("force", False))

        service = OrderEditService()
        actor = request.user if request.user.is_authenticated else None
        try:
            with revenue_follows_lines(order), intern_blijft_nul(order):
                result = service.update_order_lines(
                    order,
                    updates,
                    request_id,
                    actor_user=actor,
                    actor_type=ActorType.STAFF,
                    force=force,
                )
        except CapacityError as e:
            logger.warning(f"[api_update_order_lines] Capacity error for order {order_id}: {e}")
            return JsonResponse(
                {
                    "success": False,
                    "error": bakker_tekst(e),
                    "operation_id": operation_id,
                    "capacity": True,
                    "capacity_problems": capacity_problems_payload(e.problems),
                },
                status=400,
            )
        except ValueError as e:
            logger.warning(f"[api_update_order_lines] Validation error for order {order_id}: {e}")
            return JsonResponse(
                {"success": False, "error": str(e), "operation_id": operation_id}, status=400
            )
        except Exception as e:
            logger.error(
                f"[api_update_order_lines] Save failed for order {order_id} (operation_id: {operation_id}): {e}",
                exc_info=True,
            )
            return JsonResponse(
                {
                    "success": False,
                    "error": f"Failed to save order lines: {str(e)}",
                    "operation_id": operation_id,
                },
                status=500,
            )

        from orders.services.verschil_terugstorten import verschil_context

        verschil = verschil_context(
            Order.objects.for_tenant(tenant).prefetch_related("payments__refunds").get(pk=order.pk)
        )
        return JsonResponse(
            {
                "success": True,
                "operation_id": operation_id,
                "lines": result.get("lines", []),
                "order_total": result.get("order_total", "0.00"),
                "total_excl_vat": result.get("total_excl_vat", "0.00"),
                "vat_amount": result.get("vat_amount", "0.00"),
                "terug_te_storten": f"{verschil['terug_te_storten']:.2f}",
                "kan_via_mollie": verschil["kan_via_mollie"],
            }
        )

    except ValueError as e:
        logger.warning(f"[api_update_order_lines] Validation error for order {order_id}: {e}")
        return JsonResponse(
            {"success": False, "error": str(e), "operation_id": operation_id}, status=400
        )
    except Exception as e:
        logger.error(
            f"[api_update_order_lines] Unexpected error for order {order_id} (operation_id: {operation_id}): {e}",
            exc_info=True,
        )
        return JsonResponse(
            {"success": False, "error": str(e), "operation_id": operation_id}, status=500
        )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
@require_http_methods(["POST"])
def api_add_order_line(request: HttpRequest, order_id: int) -> JsonResponse:
    """
    API endpoint to add a new order line.

    POST /orders/<id>/lines/add
    Payload: {"product_id": int, "quantity": int}
    Returns JSON: {ok: true/false, line: {...}, totals: {...}, error: "..."}
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    order = get_object_or_404(Order.objects.for_tenant(tenant), id=order_id)

    # Split parents mogen niet bewerkt worden — bewerk de deelbestellingen.
    # Zie docs/reference/ORDER_SPLIT_INVARIANTS.md
    if order.is_split_parent:
        return JsonResponse(
            {
                "ok": False,
                "error": "Kan geen producten toevoegen aan een gesplitste bestelling. Bewerk de deelbestellingen.",
            },
            status=400,
        )

    try:
        # Buitendeur (ADR-0002): de regel-shape via de gedeelde serializer
        # (productregel XOR vrije regel). De tenant-eigen tarief-resolutie +
        # bedrag > 0 blijven fail-closed in create_free_line.
        body = json.loads(request.body)
        serializer = AddOrderLineSerializer(data=body)
        if not serializer.is_valid():
            first = next(iter(serializer.errors.values()))
            msg = first[0] if isinstance(first, list) else first
            return JsonResponse({"ok": False, "error": str(msg)}, status=400)
        validated = serializer.validated_data

        request_id = body.get("request_id")
        force = bool(body.get("force", False))
        operation_id = str(uuid.uuid4())
        service = OrderEditService()
        actor = request.user if request.user.is_authenticated else None

        try:
            with revenue_follows_lines(order), intern_blijft_nul(order):
                if validated.get("free_amount") is not None:
                    result = service.add_free_order_line(
                        order,
                        free_amount=validated["free_amount"],
                        preset_id=validated.get("preset_id"),
                        vat_category_id=validated.get("vat_category_id"),
                        description=validated.get("description", ""),
                        quantity=validated["quantity"],
                        actor_user=actor,
                        actor_type=ActorType.STAFF,
                    )
                else:
                    result = service.add_order_line(
                        order,
                        validated["product_id"],
                        validated["quantity"],
                        price_override=None,
                        request_id=request_id,
                        actor_user=actor,
                        actor_type=ActorType.STAFF,
                        force=force,
                    )
        except CapacityError as e:
            logger.warning(f"[api_add_order_line] Capacity error for order {order_id}: {e}")
            return JsonResponse(
                {
                    "ok": False,
                    "error": bakker_tekst(e),
                    "operation_id": operation_id,
                    "capacity": True,
                    "capacity_problems": capacity_problems_payload(e.problems),
                },
                status=400,
            )
        except ValueError as e:
            logger.warning(f"[api_add_order_line] Validation error for order {order_id}: {e}")
            fout: dict[str, object] = {
                "ok": False,
                "error": bakker_tekst(e),
                "operation_id": operation_id,
            }
            if isinstance(e, CapacityError):
                # De pagina herkent een cap-weigering hieraan, niet aan de Nederlandse zin.
                fout["capacity_problems"] = capacity_problems_payload(e.problems)
            return JsonResponse(fout, status=400)
        except Exception as e:
            logger.error(
                f"[api_add_order_line] Error adding line for order {order_id} (operation_id: {operation_id}): {e}",
                exc_info=True,
            )
            return JsonResponse(
                {
                    "ok": False,
                    "error": f"Failed to add order line: {str(e)}",
                    "operation_id": operation_id,
                },
                status=500,
            )

        if result.get("success"):
            line = OrderLine.objects.get(id=result["line"]["id"])

            return JsonResponse(
                {
                    "ok": True,
                    "line": {
                        "id": result["line"]["id"],
                        "product_id": result["line"]["product_id"],
                        "product_name": result["line"]["product_name"],
                        "sku": (line.product.sku or "") if line.product else "",
                        "qty": result["line"]["quantity"],
                        "unit_price": str(line.unit_price_incl_vat),
                        "line_total": result["line"]["line_total"],
                        "total_price_excl": result["line"]["total_price_excl"],
                        "total_tax": result["line"]["total_tax"],
                    },
                    "totals": {
                        "subtotal": result.get("order_total", "0.00"),
                        "total": result.get("order_total", "0.00"),
                    },
                    "order_total": result.get("order_total", "0.00"),
                    "total_excl_vat": result.get("total_excl_vat", "0.00"),
                    "vat_amount": result.get("vat_amount", "0.00"),
                    "operation_id": operation_id,
                }
            )
        else:
            return JsonResponse(
                {
                    "ok": False,
                    "error": result.get("error", "Unknown error"),
                    "operation_id": operation_id,
                },
                status=400,
            )

    except ValueError as e:
        return JsonResponse({"ok": False, "error": str(e)}, status=400)
    except Exception as e:
        logger.error(f"Error adding order line for order {order_id}: {e}", exc_info=True)
        return JsonResponse({"ok": False, "error": str(e)}, status=500)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
@require_http_methods(["POST"])
def api_notify_order_modified(request: HttpRequest, order_id: int) -> JsonResponse:
    """
    Send 'bestelling aangepast' email to customer with full order overview.

    POST /orders/<id>/notify-modified/
    Called by JS after product additions or line updates are complete.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    order = Order.objects.for_tenant(tenant).select_related("customer").get(id=order_id)

    if order.is_split_parent:
        return JsonResponse(
            {"ok": False, "error": "Kan geen notificatie sturen voor gesplitste bestelling."},
            status=400,
        )

    if not order.customer or not order.customer.email:
        return JsonResponse({"ok": False, "error": "Klant heeft geen e-mailadres."}, status=400)

    from notifications.services import send_order_modified

    try:
        sent = send_order_modified(order)
        return JsonResponse({"ok": sent})
    except Exception as e:
        logger.error(f"Error sending order modified email for order {order_id}: {e}", exc_info=True)
        return JsonResponse({"ok": False, "error": str(e)}, status=500)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
@require_http_methods(["POST"])
def api_update_remarks(request: HttpRequest, order_id: int) -> JsonResponse:
    """
    API endpoint to update order remarks (customer notes).

    POST /orders/<id>/remarks/update
    Payload: {"remarks": "...", "request_id": "<uuid>" (optional)}
    Returns JSON: {ok: true, operation_id: "...", remarks: "..."}
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    order = get_object_or_404(Order.objects.for_tenant(tenant), id=order_id)
    operation_id = str(uuid.uuid4())

    try:
        data = json.loads(request.body)
        remarks = data.get("remarks", "")
        request_id = data.get("request_id")

        if remarks is None:
            remarks = ""

        service = RemarksEditService()
        try:
            result = service.update_remarks(order, remarks, request_id)
        except Exception as e:
            logger.error(
                f"[api_update_remarks] Save failed for order {order_id} (operation_id: {operation_id}): {e}",
                exc_info=True,
            )
            return JsonResponse(
                {
                    "ok": False,
                    "error": f"Failed to save remarks: {str(e)}",
                    "operation_id": operation_id,
                },
                status=500,
            )

        return JsonResponse(
            {
                "ok": True,
                "success": True,
                "remarks": result.get("remarks", remarks),
                "operation_id": operation_id,
            }
        )

    except ValueError as e:
        logger.warning(f"[api_update_remarks] Validation error for order {order_id}: {e}")
        return JsonResponse(
            {"ok": False, "success": False, "error": str(e), "operation_id": operation_id},
            status=400,
        )
    except Exception as e:
        logger.error(
            f"[api_update_remarks] Unexpected error for order {order_id} (operation_id: {operation_id}): {e}",
            exc_info=True,
        )
        return JsonResponse(
            {"ok": False, "success": False, "error": str(e), "operation_id": operation_id},
            status=500,
        )


@api_view(["POST"])  # type: ignore[untyped-decorator]
@permission_classes([IsAuthenticated])  # type: ignore[untyped-decorator]
@role_required(TenantStaff.ROLE_EMPLOYEE)
def api_split_preview(request: DRFRequest, order_id: int) -> Response:
    """Preview een split-allocatie. POST /orders/<id>/split/preview.

    Payload: ``{child_count: 2-4, allocations, child_pickup_dates}``. Validatie
    via :class:`SplitPreviewSerializer`; geen state-change.
    """
    tenant = request.tenant
    order = get_object_or_404(Order.objects.for_tenant(tenant), id=order_id)

    serializer = SplitPreviewSerializer(
        data=request.data, context=get_split_serializer_context(request, order)
    )
    if not serializer.is_valid():
        flat_errors, line_errors = flatten_drf_errors_for_js(serializer.errors)
        return Response(
            {
                "success": False,
                "valid": False,
                "errors": flat_errors,
                "line_errors": line_errors,
            },
            status=drf_status.HTTP_400_BAD_REQUEST,
        )

    service = OrderSplitService()
    validation = service.validate_split_allocation(
        order,
        serializer.validated_data["child_count"],
        serializer.validated_data["allocations"],
        serializer.validated_data["child_pickup_dates"],
    )
    return Response(
        {
            "success": validation["valid"],
            "valid": validation["valid"],
            "errors": validation.get("errors", []),
            "line_errors": validation.get("line_errors", {}),
        }
    )


@api_view(["POST"])  # type: ignore[untyped-decorator]
@permission_classes([IsAuthenticated])  # type: ignore[untyped-decorator]
@role_required(TenantStaff.ROLE_EMPLOYEE)
def api_split_execute(request: DRFRequest, order_id: int) -> Response:
    """Voer een split uit. POST /orders/<id>/split/execute.

    Payload: ``{child_count: 2-4, allocations, child_pickup_dates}``.
    Children worden aangemaakt en per child wordt de pending->processing
    transitie gedraaid (klant-bevestigingsmail, geen factuur).
    """
    tenant = request.tenant
    order = get_object_or_404(Order.objects.for_tenant(tenant), id=order_id)

    serializer = SplitExecuteSerializer(
        data=request.data, context=get_split_serializer_context(request, order)
    )
    if not serializer.is_valid():
        flat_errors, line_errors = flatten_drf_errors_for_js(serializer.errors)
        return Response(
            {"split_ok": False, "errors": flat_errors, "line_errors": line_errors},
            status=drf_status.HTTP_400_BAD_REQUEST,
        )

    service = OrderSplitService()
    actor = request.user if request.user.is_authenticated else None
    result = service.execute_split(
        order,
        serializer.validated_data["child_count"],
        serializer.validated_data["allocations"],
        serializer.validated_data["child_pickup_dates"],
        actor=actor,
    )

    if result.get("split_ok", False):
        return Response(
            {
                "split_ok": True,
                "children": result.get("children", []),
                "operation_id": result.get("operation_id"),
                "child_pickup_dates": result.get("child_pickup_dates", {}),
            }
        )

    response_data: dict[str, object] = {
        "split_ok": False,
        "errors": result.get("errors", ["Unknown error"]),
    }
    if "line_errors" in result:
        response_data["line_errors"] = result["line_errors"]
    if "operation_id" in result:
        response_data["operation_id"] = result["operation_id"]
    return Response(response_data, status=drf_status.HTTP_400_BAD_REQUEST)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
@require_http_methods(["POST"])
def create_invoice_view(request: HttpRequest, order_id: int) -> HttpResponse:
    """Create an invoice for a completed order."""
    from orders.services.invoice_service import create_invoice_for_order

    tenant = request.tenant  # type: ignore[attr-defined]
    order = get_object_or_404(Order.objects.for_tenant(tenant), pk=order_id)

    if order.status != "completed":
        messages.error(
            request,
            "Factuur kan alleen aangemaakt worden voor afgeronde bestellingen.",
        )
        return redirect("orders:detail", order_id=order_id)

    if order.is_intern:
        # Fail-closed: een interne bestelling voor een eigen verkooppunt is geen omzet.
        messages.error(request, "Een interne bestelling krijgt geen factuur.")
        return redirect("orders:detail", order_id=order_id)

    if order.invoice is not None:
        messages.warning(request, f"Er is al een factuur: {order.invoice.invoice_number}")
        return redirect("orders:detail", order_id=order_id)

    try:
        invoice = create_invoice_for_order(order, tenant=request.tenant, actor=request.user)  # type: ignore[attr-defined]
        messages.success(request, f"Factuur {invoice.invoice_number} aangemaakt.")
    except Exception as e:
        logger.exception(f"Error creating invoice for order {order_id}")
        messages.error(request, f"Fout bij aanmaken factuur: {e}")

    return redirect("orders:detail", order_id=order_id)

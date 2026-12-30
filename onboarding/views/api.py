"""AJAX API endpoints voor de onboarding-wizard.

Bevat per-stap JSON endpoints voor producten, prijscategorieen en locaties.
"""

from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, JsonResponse
from django.shortcuts import get_object_or_404
from django.utils.text import slugify
from django.views.decorators.http import require_POST

from core.mixins import role_required
from core.models import TenantStaff
from core.services.activity_log import log_activity
from onboarding.forms import ProductCreateForm
from orders.models import PickupLocation
from payments.forms import MollieKeyForm
from payments.services_mollie_sleutel import MollieSleutelError, sla_mollie_sleutel_op
from products.models import PriceCategory, Product, ProductCategory, ProductPrice, VatCategory


@require_POST
@login_required
@role_required(TenantStaff.ROLE_OWNER)
def location_delete(request: HttpRequest, pk: int) -> JsonResponse:
    """Delete a pickup location, or deactivate it if orders exist."""
    tenant = request.tenant  # type: ignore[attr-defined]
    location = get_object_or_404(PickupLocation, pk=pk, tenant=tenant)

    # Check if orders are linked (FK is PROTECT)
    from orders.models import Order

    # tenant-unscoped: via tenant-gescoopte location
    order_count = Order.objects.filter(pickup_location=location).count()
    if order_count > 0:
        location.is_active = False
        location.save(update_fields=["is_active"])
        log_activity(
            tenant=tenant,
            actor=request.user,
            action="location_deactivated",
            target_type="location",
            target_id=location.pk,
            target_label=location.name,
            request=request,
        )
        return JsonResponse(
            {
                "deleted": False,
                "deactivated": True,
                "message": f"Locatie gedeactiveerd (er zijn {order_count} bestellingen aan gekoppeld).",
            }
        )

    loc_id, loc_name = location.pk, location.name
    location.delete()
    log_activity(
        tenant=tenant,
        actor=request.user,
        action="location_deleted",
        target_type="location",
        target_id=loc_id,
        target_label=loc_name,
        request=request,
    )
    return JsonResponse({"deleted": True})


@require_POST
@login_required
@role_required(TenantStaff.ROLE_OWNER)
def product_toggle(request: HttpRequest, pk: int) -> JsonResponse:
    """Toggle a product's is_active status."""
    tenant = request.tenant  # type: ignore[attr-defined]
    product = get_object_or_404(Product, pk=pk, tenant=tenant)
    product.is_active = not product.is_active
    product.save(update_fields=["is_active"])
    log_activity(
        tenant=tenant,
        actor=request.user,
        action="product_activated" if product.is_active else "product_deactivated",
        target_type="product",
        target_id=product.pk,
        target_label=product.name,
        request=request,
    )
    return JsonResponse({"is_active": product.is_active})


@require_POST
@login_required
@role_required(TenantStaff.ROLE_OWNER)
def product_update_price(request: HttpRequest, pk: int) -> JsonResponse:
    """Update the price for a product in a specific category."""
    tenant = request.tenant  # type: ignore[attr-defined]
    product = get_object_or_404(Product, pk=pk, tenant=tenant)

    try:
        data = json.loads(request.body)
        new_price = Decimal(str(data["price"]))
        category_id = data.get("category_id")
        if new_price < 0:
            return JsonResponse({"error": "Prijs mag niet negatief zijn"}, status=400)
    except (json.JSONDecodeError, KeyError, InvalidOperation):
        return JsonResponse({"error": "Ongeldige prijs"}, status=400)

    # Find category: use provided category_id or fall back to retail
    if category_id:
        cat = PriceCategory.objects.filter(pk=category_id, tenant=tenant).first()
    else:
        cat = PriceCategory.objects.filter(tenant=tenant, slug="retail").first()

    if not cat:
        return JsonResponse({"error": "Prijscategorie niet gevonden"}, status=400)

    pp, _created = ProductPrice.objects.update_or_create(
        product=product,
        category=cat,
        defaults={"price": new_price},
    )
    from pricing.utils import quantize_for_display

    return JsonResponse(
        {
            "price": str(quantize_for_display(pp.price)),
            "category_id": cat.pk,
            "is_available": pp.is_available,
        }
    )


@require_POST
@login_required
@role_required(TenantStaff.ROLE_OWNER)
def product_toggle_availability(request: HttpRequest, pk: int) -> JsonResponse:
    """Toggle is_available on a ProductPrice for a specific category."""
    tenant = request.tenant  # type: ignore[attr-defined]
    product = get_object_or_404(Product, pk=pk, tenant=tenant)

    try:
        data = json.loads(request.body)
        category_id = data.get("category_id")
    except json.JSONDecodeError:
        return JsonResponse({"error": "Ongeldige data"}, status=400)

    if not category_id:
        return JsonResponse({"error": "category_id is verplicht"}, status=400)

    cat = PriceCategory.objects.filter(pk=category_id, tenant=tenant).first()
    if not cat:
        return JsonResponse({"error": "Prijscategorie niet gevonden"}, status=400)

    # Get or create ProductPrice (need a record to toggle)
    pp, created = ProductPrice.objects.get_or_create(
        product=product,
        category=cat,
        defaults={"price": Decimal("0.00"), "is_available": True},
    )

    if not created:
        pp.is_available = not pp.is_available
        pp.save(update_fields=["is_available", "updated_at"])

    return JsonResponse({"is_available": pp.is_available, "category_id": cat.pk})


# ---------------------------------------------------------------------------
# AJAX API endpoints for the ordering step (price category CRUD)
# ---------------------------------------------------------------------------


@require_POST
@login_required
@role_required(TenantStaff.ROLE_OWNER)
def category_create(request: HttpRequest) -> JsonResponse:
    """Create a new price category for the tenant."""
    tenant = request.tenant  # type: ignore[attr-defined]

    try:
        data = json.loads(request.body)
        name = data.get("name", "").strip()
    except json.JSONDecodeError:
        return JsonResponse({"error": "Ongeldige data"}, status=400)

    if not name:
        return JsonResponse({"error": "Naam is verplicht"}, status=400)

    slug = slugify(name)
    if not slug:
        return JsonResponse({"error": "Ongeldige naam"}, status=400)

    if PriceCategory.objects.filter(tenant=tenant, slug=slug).exists():
        return JsonResponse({"error": f"Klantgroep '{name}' bestaat al"}, status=400)

    display_incl_vat = data.get("display_incl_vat", True)

    cat = PriceCategory.objects.create(
        tenant=tenant,
        name=name,
        slug=slug,
        is_default=False,
        display_incl_vat=bool(display_incl_vat),
        allowed_payment_methods=["mollie", "on_account"],
    )
    log_activity(
        tenant=tenant,
        actor=request.user,
        action="price_category_created",
        target_type="price_category",
        target_id=cat.pk,
        target_label=cat.name,
        request=request,
    )
    return JsonResponse(
        {
            "id": cat.pk,
            "name": cat.name,
            "slug": cat.slug,
            "display_incl_vat": cat.display_incl_vat,
        }
    )


@require_POST
@login_required
@role_required(TenantStaff.ROLE_OWNER)
def category_delete(request: HttpRequest, pk: int) -> JsonResponse:
    """Delete a non-default price category."""
    from customers.models import Customer

    tenant = request.tenant  # type: ignore[attr-defined]
    cat = get_object_or_404(PriceCategory, pk=pk, tenant=tenant)

    if cat.is_default:
        return JsonResponse({"error": "Standaard categorie kan niet verwijderd worden"}, status=400)

    # Block deletion if customers are linked (PROTECT FK)
    # tenant-unscoped: via tenant-gescoopte price_category
    if Customer.objects.filter(price_category=cat).exists():
        return JsonResponse(
            {"error": "Er zijn nog klanten gekoppeld aan deze klantgroep"},
            status=400,
        )

    # Delete related ProductPrices first (PROTECT FK), then the category
    ProductPrice.objects.filter(category=cat).delete()
    cat_id, cat_name = cat.pk, cat.name
    cat.delete()
    log_activity(
        tenant=tenant,
        actor=request.user,
        action="price_category_deleted",
        target_type="price_category",
        target_id=cat_id,
        target_label=cat_name,
        request=request,
    )

    return JsonResponse({"deleted": True})


# ---------------------------------------------------------------------------
# AJAX API endpoints for the products step (create + archive)
# ---------------------------------------------------------------------------


@require_POST
@login_required
@role_required(TenantStaff.ROLE_OWNER)
def product_create(request: HttpRequest) -> JsonResponse:
    """Create a new product with optional prices and image."""
    tenant = request.tenant  # type: ignore[attr-defined]

    form = ProductCreateForm(request.POST, request.FILES, tenant=tenant)
    if not form.is_valid():
        first_error = next(iter(form.errors.values()))[0]
        return JsonResponse({"error": str(first_error)}, status=400)

    d = form.cleaned_data

    # Validate all prices BEFORE creating the product (dynamic price_{cat_id} loop)
    price_entries: list[tuple[PriceCategory, Decimal]] = []
    for key, value in request.POST.items():
        if key.startswith("price_") and value:
            try:
                cat_id = int(key.replace("price_", ""))
                price_val = Decimal(str(value))
                if price_val < 0:
                    return JsonResponse({"error": "Prijs mag niet negatief zijn"}, status=400)
                price_cat = PriceCategory.objects.filter(pk=cat_id, tenant=tenant).first()
                if price_cat:
                    price_entries.append((price_cat, price_val))
            except (ValueError, InvalidOperation):
                return JsonResponse({"error": f"Ongeldige prijs: '{value}'"}, status=400)

    # Resolve VAT category (clean geeft None voor onbestaand pk)
    vat_category_id = d.get("vat_category_id")
    if vat_category_id:
        vat_cat = VatCategory.objects.filter(pk=vat_category_id, tenant=tenant).first()
    else:
        vat_cat = VatCategory.objects.filter(tenant=tenant, slug="laag").first()

    # All prices valid - now create product
    product = Product(
        tenant=tenant,
        name=d["name"],
        short_description=d["short_description"],
        weight_display=d["weight_display"],
        is_active=True,
        vat_category=vat_cat,
    )

    # Foto: al gevalideerd door het formulier (validate_uploaded_image)
    if d["image"]:
        product.image = d["image"]

    product.save()

    # Assign product category if provided
    if d["category"]:
        cat = ProductCategory.objects.filter(tenant=tenant, name=d["category"]).first()
        if cat:
            product.categories.add(cat)

    # Create validated prices
    for price_cat, price_val in price_entries:
        ProductPrice.objects.create(
            product=product,
            category=price_cat,
            price=price_val,
        )

    log_activity(
        tenant=tenant,
        actor=request.user,
        action="product_created",
        target_type="product",
        target_id=product.pk,
        target_label=product.name,
        request=request,
    )
    return JsonResponse(
        {
            "id": product.pk,
            "name": product.name,
        }
    )


@require_POST
@login_required
@role_required(TenantStaff.ROLE_OWNER)
def product_update_vat(request: HttpRequest, pk: int) -> JsonResponse:
    """Update the VAT category for a product."""
    tenant = request.tenant  # type: ignore[attr-defined]
    product = get_object_or_404(Product, pk=pk, tenant=tenant)

    try:
        data = json.loads(request.body)
        vat_category_id = data.get("vat_category_id")
    except json.JSONDecodeError:
        return JsonResponse({"error": "Ongeldige data"}, status=400)

    vat_cat = get_object_or_404(VatCategory, pk=vat_category_id, tenant=tenant)
    product.vat_category = vat_cat
    product.save(update_fields=["vat_category", "updated_at"])
    return JsonResponse({"vat_category_id": vat_cat.pk})


@require_POST
@login_required
@role_required(TenantStaff.ROLE_OWNER)
def product_update_short_description(request: HttpRequest, pk: int) -> JsonResponse:
    """Update the short_description (tile) for a product."""
    tenant = request.tenant  # type: ignore[attr-defined]
    product = get_object_or_404(Product, pk=pk, tenant=tenant)

    try:
        data = json.loads(request.body)
        short_description = data.get("short_description", "").strip()
    except json.JSONDecodeError:
        return JsonResponse({"error": "Ongeldige data"}, status=400)

    product.short_description = short_description
    product.save(update_fields=["short_description", "updated_at"])
    return JsonResponse({"short_description": product.short_description})


@require_POST
@login_required
@role_required(TenantStaff.ROLE_OWNER)
def product_update_name(request: HttpRequest, pk: int) -> JsonResponse:
    """Update the name of a product (inline edit in de Producten-stap)."""
    tenant = request.tenant  # type: ignore[attr-defined]
    product = get_object_or_404(Product, pk=pk, tenant=tenant)

    try:
        data = json.loads(request.body)
        name = data.get("name", "").strip()
    except json.JSONDecodeError:
        return JsonResponse({"error": "Ongeldige data"}, status=400)

    if not name:
        return JsonResponse({"error": "Naam is verplicht"}, status=400)
    if len(name) > 200:
        return JsonResponse({"error": "Naam mag maximaal 200 tekens zijn"}, status=400)

    product.name = name
    product.save(update_fields=["name", "updated_at"])
    log_activity(
        tenant=tenant,
        actor=request.user,
        action="onboarding_product_name_updated",
        target_type="product",
        target_id=product.pk,
        target_label=product.name,
        request=request,
    )
    return JsonResponse({"name": product.name})


@require_POST
@login_required
@role_required(TenantStaff.ROLE_OWNER)
def product_update_category(request: HttpRequest, pk: int) -> JsonResponse:
    """Update the primary category for a product."""
    tenant = request.tenant  # type: ignore[attr-defined]
    product = get_object_or_404(Product, pk=pk, tenant=tenant)

    try:
        data = json.loads(request.body)
        category_name = data.get("category", "").strip()
    except json.JSONDecodeError:
        return JsonResponse({"error": "Ongeldige data"}, status=400)

    # Clear existing categories
    product.categories.clear()

    # Set new category if provided
    if category_name:
        cat = ProductCategory.objects.filter(tenant=tenant, name=category_name).first()
        if cat:
            product.categories.add(cat)

    new_categories = list(product.categories.values_list("name", flat=True))
    return JsonResponse({"categories": new_categories})


# ---------------------------------------------------------------------------
# Mollie checkout-key self-service (Live-stap)
# ---------------------------------------------------------------------------


@require_POST
@login_required
@role_required(TenantStaff.ROLE_OWNER)
def mollie_key_save(request: HttpRequest) -> JsonResponse:
    """Sla de Mollie checkout-key op na een geslaagde live test (owner-only).

    Twee lagen: ``MollieKeyForm`` valideert de vorm (buitendeur, nette 400);
    ``sla_mollie_sleutel_op`` test de key live tegen Mollie (fail-closed vangnet).
    Alleen een geverifieerde key landt in ``tenant.mollie_api_key`` - een kapotte
    key wordt nooit opgeslagen (geen vals-groen). Owner-only: een betaal-
    credential is gevoeliger dan de overige stap-endpoints. De key wordt nooit
    teruggegeven in de JSON (gevoelig), alleen of het een live- of test-key is.
    """
    tenant = request.tenant  # type: ignore[attr-defined]

    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Ongeldige data"}, status=400)

    form = MollieKeyForm(data)
    if not form.is_valid():
        first_error = next(iter(form.errors.values()))[0]
        return JsonResponse({"error": str(first_error)}, status=400)

    try:
        mode = sla_mollie_sleutel_op(
            tenant, form.cleaned_data["mollie_api_key"], actor=request.user, request=request
        )
    except MollieSleutelError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse({"saved": True, "mode": mode})


@require_POST
@login_required
@role_required(TenantStaff.ROLE_OWNER)
def product_archive(request: HttpRequest, pk: int) -> JsonResponse:
    """Archive a product (soft delete)."""
    tenant = request.tenant  # type: ignore[attr-defined]
    product = get_object_or_404(Product, pk=pk, tenant=tenant)

    product.is_archived = True
    product.is_active = False
    product.save(update_fields=["is_archived", "is_active", "updated_at"])

    return JsonResponse({"archived": True})

"""Product views for backoffice."""

from __future__ import annotations

import json
from typing import Any

from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q
from django.http import HttpRequest, JsonResponse
from django.utils.text import slugify
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST
from django.views.generic import TemplateView

from core.allergen_labels import allergeen_label
from core.constants import EU_ALLERGEN_CODES, EU_ALLERGEN_HINTS
from core.mixins import BackofficeLoginRequiredMixin, RoleRequiredMixin, role_required
from core.models import TenantStaff
from kassa.models import ProductieSoort
from products.forms import ReceptVoorafForm
from products.models import PriceCategory, Product, ProductCategory, VatCategory
from products.serializers import CategoryUpdateSerializer
from sourcing.models import Supplier


class ProductListView(BackofficeLoginRequiredMixin, RoleRequiredMixin, TemplateView):
    required_role = TenantStaff.ROLE_BAKER

    """Product list page with tabs and API-driven table."""

    template_name = "backoffice/products/list.html"

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        context = super().get_context_data(**kwargs)
        tenant = self.request.tenant  # type: ignore[attr-defined]
        qs = Product.objects.for_tenant(tenant).parents_only()
        # Eén aggregate i.p.v. 3 losse COUNT-queries; exact dezelfde filters als
        # de active()/inactive()/archived() queryset-methodes. parents_only blijft
        # de basis, dus varianten tellen niet mee.
        counts = qs.aggregate(
            active=Count("pk", filter=Q(is_archived=False, is_active=True)),
            inactive=Count("pk", filter=Q(is_archived=False, is_active=False)),
            archived=Count("pk", filter=Q(is_archived=True)),
        )
        context["active_count"] = counts["active"]
        context["inactive_count"] = counts["inactive"]
        context["archived_count"] = counts["archived"]
        context["categories_data"] = list(
            ProductCategory.objects.for_tenant(tenant)
            .filter(is_active=True)
            .values("id", "name", "slug")
        )
        # Bakkerij-brede voorraad-schakelaar: zonder die vlag toont het snelpaneel
        # geen voorraad-rij, net als het productformulier.
        context["tenant_voorraad_actief"] = bool(getattr(tenant, "voorraad_actief", False))
        # Kolom "Ophaalpunt" in de categorietabel alleen als het ophaalpunt aan staat.
        context["ophaalpunt_aan"] = bool(getattr(tenant, "selfservice_pickup_enabled", False))
        return context


def _form_context(tenant: Any) -> dict[str, Any]:
    """Shared context for product create/edit views."""
    cat_qs = ProductCategory.objects.for_tenant(tenant)
    categories = list(
        cat_qs.filter(is_active=True).order_by("display_order").values("id", "name", "slug")
    )
    qs = PriceCategory.objects.for_tenant(tenant)
    price_categories = list(
        qs.filter(is_active=True)
        .order_by("display_order")
        .values(
            "id", "name", "slug", "display_incl_vat", "source_category_id", "discount_percentage"
        )
    )
    vat_qs = VatCategory.objects.for_tenant(tenant)
    vat_categories = [
        {"id": vc.id, "name": vc.name, "slug": vc.slug, "rate": float(vc.rate)}
        for vc in vat_qs.order_by("name")
    ]

    # Voorstel-tarief voor het formulier: zonder btw-categorie is een product niet
    # te bestellen (order_create kapt af), en het veld staat alleen bij staff_level
    # >= 40 in beeld. Laag is het normale tarief voor eten; de onboarding-import
    # valt op dezelfde slug terug.
    default_vat = vat_qs.filter(slug="laag").first() or vat_qs.order_by("name").first()

    allergens = [{"code": code, "label": allergeen_label(code)} for code in EU_ALLERGEN_CODES]

    # Convert tuple values to lists for JSON serialization
    allergen_hints = {code: list(terms) for code, terms in EU_ALLERGEN_HINTS.items()}

    return {
        "categories_data": categories,
        "price_categories_data": price_categories,
        "vat_categories_data": vat_categories,
        "vat_categories": vat_qs.order_by("name"),
        "default_vat_category_id": default_vat.id if default_vat else None,
        "allergens_data": allergens,
        "allergen_hints_data": allergen_hints,
        # Algemene besteltijd (tenant) voor het concrete effectief-preview op de
        # product-bewerkpagina: effectief = max(deze dagen, product-ondergrens),
        # plus de cutoff-tijd voor het weekdag-voorbeeld.
        "tenant_order_cutoff_days": tenant.order_cutoff_days,
        "tenant_cutoff_time": tenant.cutoff_time.strftime("%H:%M") if tenant.cutoff_time else "",
        # Bakkerij-brede voorraad-schakelaar (tab Recepturen). Staat die uit, dan
        # blijft het voorraad-blok in de kaart Beschikbaarheid verborgen: een
        # schuifje dat niets doet is erger dan geen schuifje.
        "tenant_voorraad_actief": bool(getattr(tenant, "voorraad_actief", False)),
        # Keuzelijst "Waar is het geteeld?" uit het model, zodat de labels op één plek staan.
        "bio_landbouw_choices": Product.BIO_LANDBOUW_CHOICES,
        # Keuzelijst "Van welke leverancier?" (herkomst op de openbare pagina).
        "leveranciers": Supplier.objects.for_tenant(tenant).filter(is_active=True).order_by("name"),
        # Keuzelijst "Naar welke bon?" (bonprinters, ADR-0024); leeg = geen productiebon.
        "productie_soorten": ProductieSoort.objects.for_tenant(tenant),
        # Keuzelijst "Wat zit erin?" bij een recept (infoloop recept en product).
        "receptproducten_keuze": Product.objects.for_tenant(tenant)
        .filter(is_digitaal=False, parent__isnull=True, is_archived=False)
        .order_by("name")
        .values("id", "name"),
    }


class ProductCreateView(BackofficeLoginRequiredMixin, RoleRequiredMixin, TemplateView):
    required_role = TenantStaff.ROLE_BAKER

    """Product create form page."""

    template_name = "backoffice/products/form.html"

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        context = super().get_context_data(**kwargs)
        context["is_new"] = True
        fc = _form_context(self.request.tenant)  # type: ignore[attr-defined]
        context.update(fc)
        context["form_config_data"] = {
            "is_new": True,
            "categories": fc["categories_data"],
            "price_categories": fc["price_categories_data"],
            "vat_categories": fc["vat_categories_data"],
            "default_vat_category": fc["default_vat_category_id"],
            "allergens": fc["allergens_data"],
            "tenant_order_cutoff_days": fc["tenant_order_cutoff_days"],
            "tenant_cutoff_time": fc["tenant_cutoff_time"],
            "tenant_voorraad_actief": fc["tenant_voorraad_actief"],
            "recept_vooraf": self._recept_vooraf(),
        }
        return context

    def _recept_vooraf(self) -> dict[str, Any] | None:
        """ "Product koppelen" vanaf een recept: dat recept staat vooraf ingevuld (alleen eigen bakkerij)."""
        form = ReceptVoorafForm(self.request.GET, tenant=self.request.tenant)  # type: ignore[attr-defined]
        recept = form.cleaned_data["recept"] if form.is_valid() else None
        return {"id": recept.pk, "name": recept.name} if recept else None


class ProductUpdateView(BackofficeLoginRequiredMixin, RoleRequiredMixin, TemplateView):
    required_role = TenantStaff.ROLE_BAKER

    """Product edit form page."""

    template_name = "backoffice/products/form.html"

    def get_context_data(self, **kwargs: Any) -> dict[str, Any]:
        context = super().get_context_data(**kwargs)
        context["is_new"] = False
        context["product_id"] = self.kwargs["pk"]
        fc = _form_context(self.request.tenant)  # type: ignore[attr-defined]
        context.update(fc)
        context["form_config_data"] = {
            "is_new": False,
            "product_id": self.kwargs["pk"],
            "categories": fc["categories_data"],
            "price_categories": fc["price_categories_data"],
            "vat_categories": fc["vat_categories_data"],
            "default_vat_category": fc["default_vat_category_id"],
            "allergens": fc["allergens_data"],
            "tenant_order_cutoff_days": fc["tenant_order_cutoff_days"],
            "tenant_cutoff_time": fc["tenant_cutoff_time"],
            "tenant_voorraad_actief": fc["tenant_voorraad_actief"],
        }
        return context


# ── ProductCategory CRUD API ──────────────────────────────────────


def _unique_slug(name: str, tenant_id: int) -> str:
    """Generate a unique slug for a ProductCategory within a tenant.

    Checks existing slugs in one query, then picks the first available suffix.
    """
    base = slugify(name) or "category"
    existing = set(
        ProductCategory.objects.filter(
            tenant_id=tenant_id,
            slug__startswith=base,
        ).values_list("slug", flat=True)
    )
    if base not in existing:
        return base
    counter = 2
    while f"{base}-{counter}" in existing:
        counter += 1
    return f"{base}-{counter}"


def _serialize_category(cat: ProductCategory, product_count: int | None = None) -> dict[str, Any]:
    """Serialize a ProductCategory to a JSON-safe dict."""
    data: dict[str, Any] = {
        "id": cat.pk,
        "name": cat.name,
        "slug": cat.slug,
        "is_active": cat.is_active,
        "show_in_pos": cat.show_in_pos,
        "show_in_webshop": cat.show_in_webshop,
        "hide_products_from_webshop": cat.hide_products_from_webshop,
        "hide_products_from_ophaalpunt": cat.hide_products_from_ophaalpunt,
        "display_order": cat.display_order,
        "ledger_category": cat.ledger_category,
        "zoektekst": cat.zoektekst,
    }
    if product_count is not None:
        data["product_count"] = product_count
    else:
        data["product_count"] = cat.products.count()
    return data


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@require_GET
def category_list_api(request: HttpRequest) -> JsonResponse:
    """Return categories + de huidige Alles-tab-positie voor de huidige tenant.

    Respons-vorm: ``{"categories": [...], "alles_order": N}``. ``alles_order`` is
    de positie van de Alles-tab op de gedeelde volgorde-schaal (default 0 = eerst);
    de backoffice-frontend tekent de Alles-rij daarmee op de juiste plek (COMMIT_3).
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    categories = (
        ProductCategory.objects.for_tenant(tenant)
        .annotate(product_count=Count("products"))
        .order_by("display_order", "name")
    )
    data = [_serialize_category(cat, product_count=cat.product_count) for cat in categories]
    return JsonResponse({"categories": data, "alles_order": tenant.webshop_alles_order})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@require_POST
def category_create_api(request: HttpRequest) -> JsonResponse:
    """Create a new ProductCategory."""
    tenant = request.tenant  # type: ignore[attr-defined]
    body: dict[str, Any] = json.loads(request.body)

    name = (body.get("name") or "").strip()
    if not name:
        return JsonResponse({"error": _("Naam is verplicht.")}, status=400)

    slug = _unique_slug(name, tenant.pk)

    max_order = (
        ProductCategory.objects.for_tenant(tenant)
        .order_by("-display_order")
        .values_list("display_order", flat=True)
        .first()
    )
    display_order = (max_order or 0) + 1

    cat = ProductCategory.objects.create(
        tenant=tenant,
        name=name,
        slug=slug,
        is_active=body.get("is_active", True),
        show_in_pos=body.get("show_in_pos", False),
        show_in_webshop=body.get("show_in_webshop", True),
        display_order=display_order,
        ledger_category=body.get("ledger_category", ""),
    )
    return JsonResponse(_serialize_category(cat), status=201)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
def category_update_api(request: HttpRequest, pk: int) -> JsonResponse:
    """Update an existing ProductCategory (PATCH only)."""
    if request.method != "PATCH":
        return JsonResponse({"error": "Method not allowed."}, status=405)

    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        cat = ProductCategory.objects.for_tenant(tenant).get(pk=pk)
    except ProductCategory.DoesNotExist:
        return JsonResponse({"error": _("Categorie niet gevonden.")}, status=404)

    serializer = CategoryUpdateSerializer(data=json.loads(request.body))
    if not serializer.is_valid():
        return JsonResponse({"errors": serializer.errors}, status=400)

    # Alleen de meegestuurde velden zetten (partial update): validated_data bevat
    # geen afwezige velden omdat ze required=False zonder default zijn.
    for field, value in serializer.validated_data.items():
        setattr(cat, field, value)

    cat.save()
    return JsonResponse(_serialize_category(cat))


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
def category_delete_api(request: HttpRequest, pk: int) -> JsonResponse:
    """Delete a ProductCategory (DELETE only). 409 if it has products."""
    if request.method != "DELETE":
        return JsonResponse({"error": "Method not allowed."}, status=405)

    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        cat = ProductCategory.objects.for_tenant(tenant).get(pk=pk)
    except ProductCategory.DoesNotExist:
        return JsonResponse({"error": _("Categorie niet gevonden.")}, status=404)

    if cat.products.exists():
        return JsonResponse(
            {"error": _("Categorie heeft producten en kan niet verwijderd worden.")},
            status=409,
        )

    cat.delete()
    return JsonResponse({}, status=204)

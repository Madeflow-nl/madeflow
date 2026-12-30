"""Backoffice product-management API.

CRUD op `Product`, `ProductPrice` en de @action-endpoints (duplicate,
archive, restore, toggle, changelog). Authenticated met `RolePermission`
(``ROLE_BAKER``). Voor `ProductOption`-CRUD zie ``product_options.py``.
Voor de publieke shop-list zie ``webshop_catalog.py``.
"""

from __future__ import annotations

from typing import Any

from django.db.models import BooleanField, Case, F, Prefetch, Q, QuerySet, Value, When
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status as http_status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.viewsets import ModelViewSet

from api.serializers import (
    CapacityBreakdownQuerySerializer,
    CapacityBreakdownSerializer,
    CapacityOverrideSerializer,
    ProductChangeLogSerializer,
    ProductManagementSerializer,
)
from api.serializers.product_dupliceer import ProductDupliceerSerializer
from api.views._pricing_processor import process_price_payload
from core.models import TenantStaff
from core.permissions import RolePermission
from core.services.activity_log import log_activity
from products.models import (
    DailyCapacityOverride,
    PeriodCapacityLimit,
    PriceCategory,
    Product,
    ProductChangeLog,
    ProductPrice,
)
from products.services import get_capacity_breakdown, set_daily_capacity_override
from products.services.stock_layer import bulk_stock_layers
from recipes.services.productgewicht import bij_koppelen, zet_productgetallen
from recipes.services.sync_products import _NUTRITION_FIELDS


class ProductViewSet(ModelViewSet):  # type: ignore[misc]
    """Product management API for backoffice."""

    serializer_class = ProductManagementSerializer
    permission_classes = [IsAuthenticated, RolePermission]
    required_role = TenantStaff.ROLE_BAKER

    def get_queryset(self) -> QuerySet[Product]:
        tenant = self.request.tenant
        qs = Product.objects.for_tenant(tenant).select_related(
            "recipe", "parent", "vat_category", "massabalans_ingredient"
        )

        # Detail actions need access to all products (incl. archived)
        if self.action == "list":
            qs = qs.parents_only()
            tab = self.request.query_params.get("tab", "active")
            if tab == "active":
                qs = qs.active()
            elif tab == "inactive":
                qs = qs.inactive()
            elif tab == "archived":
                qs = qs.archived()

            search = self.request.query_params.get("q")
            if search:
                qs = qs.filter(Q(name__icontains=search) | Q(sku__icontains=search))

            category = self.request.query_params.get("category")
            if category:
                qs = qs.filter(categories__slug=category)

        # Annotate is_recipe_stale for efficient list rendering
        qs = qs.annotate(
            _is_recipe_stale=Case(
                When(recipe__isnull=True, then=Value(False)),
                When(recipe_synced_at__isnull=True, recipe__isnull=False, then=Value(True)),
                When(recipe_synced_at__lt=F("recipe__updated_at"), then=Value(True)),
                default=Value(False),
                output_field=BooleanField(),
            )
        )

        return qs.prefetch_related(  # type: ignore[no-any-return]
            "prices__category",
            "categories",
            "options",
            "period_limits",
            # Toekomstige dag-overrides (matrix-caps) voor de rij-payload; 1 vaste
            # query voor de hele lijst, to_attr zodat de serializer de gefilterde
            # set leest (de related_name zelf blijft ongefilterd).
            Prefetch(
                "capacity_overrides",
                queryset=DailyCapacityOverride.objects.filter(
                    tenant=tenant, date__gte=timezone.localdate()
                ).order_by("date"),
                to_attr="future_capacity_overrides",
            ),
            # parent__prices voedt de variant-detail parent-prijs-fallback in de
            # prefetch-bewuste prijsopbouw (pricing.prefetched). Kost 0 queries
            # in de list (parents_only -> parent is None), 1 bij variant-detail.
            "parent__prices",
            "variants__prices__category",
            "variants__vat_category",
        )

    def get_serializer_context(self) -> dict[str, Any]:
        """Lever de tenant-categorieen mee zodat de serializer N+1 vermijdt.

        ``active_categories`` voedt ``get_prices``; ``default_category`` voedt de
        per-variant default-prijs en display_incl_vat. Eenmalig per request i.p.v.
        per (variant-)object.
        """
        context: dict[str, Any] = super().get_serializer_context()
        tenant = self.request.tenant
        context["active_categories"] = list(
            PriceCategory.objects.for_tenant(tenant)
            .filter(is_active=True)
            .select_related("source_category")
            .order_by("display_order")
        )
        context["default_category"] = PriceCategory.objects.filter(
            tenant=tenant, is_default=True
        ).first()
        context["voorraad_lagen"] = _voorraad_lagen(tenant)
        return context

    def perform_create(self, serializer: ProductManagementSerializer) -> None:
        tenant = self.request.tenant
        product = serializer.save(tenant=tenant)
        ProductChangeLog.objects.create(
            product=product,
            user=self.request.user,
            action="created",
        )

    def perform_update(self, serializer: ProductManagementSerializer) -> None:
        old = self.get_object()
        changes = _compute_changes(old, serializer.validated_data)
        old_limits = _capacity_limits_snapshot(old)
        oude_pdf = old.download_bestand.name or ""

        # Skip serializer.save() bij lege validated_data (bijv. prijs-only PATCH)
        # om te voorkomen dat alle velden (incl. image) worden teruggeschreven.
        if serializer.validated_data:
            product = serializer.save()
            if changes:
                ProductChangeLog.objects.create(
                    product=product,
                    user=self.request.user,
                    action="updated",
                    changes=changes,
                )
        else:
            product = old

        self._process_prices(product)
        self._log_capacity_limit_changes(old_limits, product)
        if "download_bestand" in serializer.validated_data:
            log_activity(
                tenant=self.request.tenant,
                actor=self.request.user,
                action="download_bestand_gewijzigd",
                target_type="product",
                target_id=product.pk,
                target_label=product.name,
                changes={"download_bestand": bool(product.download_bestand)},
                request=self.request,
            )
            from products.services.download_voorbeeld import (
                maak_download_voorbeeld,
                ruim_oude_download_op,
            )

            maak_download_voorbeeld(product)  # plaatje van het blad voor de recept-mail
            ruim_oude_download_op(product, oude_pdf)

    def _log_capacity_limit_changes(self, old_limits: dict[str, Any], product: Product) -> None:
        """Elke limiet-wijziging via PATCH landt in het activity-log.

        Dekt het gat dat dit pad eerder alleen ProductChangeLog schreef; de
        dag-override logt al via de gedeelde service (capacity_override.py).
        """
        new_limits = _capacity_limits_snapshot(product)
        delta: dict[str, Any] = {
            key: {"old": old_limits[key], "new": new_limits[key]}
            for key in ("daily_capacity", "weekly_capacity", "houd_voorraad", "period_limits")
            if old_limits[key] != new_limits[key]
        }
        if not delta:
            return
        log_activity(
            tenant=self.request.tenant,
            actor=self.request.user,
            action="capacity_limit_updated",
            target_type="product",
            target_id=product.pk,
            target_label=product.name,
            changes=delta,
            request=self.request,
        )

    def _process_prices(self, product: Product) -> None:
        """Process price-update payload via shared helper.

        Logic verhuisd naar `api.views._pricing_processor.process_price_payload`
        om deze viewset onder 400 regels te houden (ADR-0001). Dual-payload-
        tolerantie en ChangeLog-audit daar.
        """
        process_price_payload(self.request.data, product, self.request.user)

    @action(detail=True, methods=["post"])  # type: ignore[untyped-decorator]
    def duplicate(self, request: Request, pk: int | None = None) -> Response:
        """Smart duplicate with options."""
        original = self.get_object()
        opties = ProductDupliceerSerializer(data=request.data)
        opties.is_valid(raise_exception=True)
        name = opties.validated_data.get("name") or f"{original.name} (kopie)"
        copy_prices = opties.validated_data["copy_prices"]
        copy_categories = opties.validated_data["copy_categories"]
        copy_recipe = opties.validated_data["copy_recipe"]

        new_product = Product.objects.create(
            tenant=original.tenant,
            name=name,
            description=original.description,
            ingredients_text=original.ingredients_text,
            # Voor de declaratie precies als het origineel (hertest f773babbb L2; de productowner 10 dec,
            # "1a2a"): wat MadeFlow schreef volgt het recept, een eigen tekst houdt zijn
            # waarschuwing. Zonder recept volgt de tekst niets meer.
            recipe_ingredients_text=original.recipe_ingredients_text if copy_recipe else None,
            allergenen_buiten_tekst=list(original.allergenen_buiten_tekst or []),
            # Voeding en sync-moment ook (productowner 10 dec, "1a"): geen "Sync nu" op de kopie en de
            # voeding blijft in de webshop. Het sync-moment gaat ook mee zonder recept, anders mist
            # de webshop de NEVO-bronregel bij de voedingstabel (poort d21ce270d, middel 1).
            **{veld: getattr(original, veld) for veld in _NUTRITION_FIELDS},
            recipe_synced_at=original.recipe_synced_at,
            allergens=original.allergens,
            weight_display=original.weight_display,
            tags=list(original.tags),
            vat_category=original.vat_category,
            recipe=original.recipe if copy_recipe else None,
            # Een kopie is een concept tot de bakker hem aanzet (productowner 10 dec 2026, "6b").
            is_active=opties.validated_data["zichtbaar"],
        )
        zet_productgetallen(
            new_product, weight_grams=original.weight_grams, actor=request.user, request=request
        )
        if new_product.recipe_id is not None:
            bij_koppelen(new_product, actor=request.user, request=request)

        if copy_categories:
            new_product.categories.set(original.categories.all())

        if copy_prices:
            for pp in original.prices.all():
                ProductPrice.objects.create(
                    product=new_product,
                    category=pp.category,
                    price=pp.price,
                    is_available=pp.is_available,
                )

        ProductChangeLog.objects.create(
            product=new_product,
            user=request.user,
            action="duplicated",
            changes={"source_product_id": original.pk},
        )

        serializer = self.get_serializer(new_product)
        return Response(serializer.data, status=http_status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"], url_path="archive")  # type: ignore[untyped-decorator]
    def archive_product(self, request: Request, pk: int | None = None) -> Response:
        """Archive product and its variants."""
        product = self.get_object()
        product.archive()
        ProductChangeLog.objects.create(
            product=product,
            user=request.user,
            action="archived",
        )
        return Response({"status": "archived"})

    @action(detail=True, methods=["post"])  # type: ignore[untyped-decorator]
    def restore(self, request: Request, pk: int | None = None) -> Response:
        """Restore archived product."""
        product = self.get_object()
        product.restore()
        ProductChangeLog.objects.create(
            product=product,
            user=request.user,
            action="restored",
        )
        return Response({"status": "restored"})

    @action(detail=True, methods=["patch"])  # type: ignore[untyped-decorator]
    def toggle(self, request: Request, pk: int | None = None) -> Response:
        """Quick toggle voor is_active of hide_from_webshop (quickview/kebab)."""
        product = self.get_object()
        field = request.data.get("field")
        if field == "is_active":
            product.is_active = not product.is_active
            product.save(update_fields=["is_active", "updated_at"])
        elif field == "hide_from_webshop":
            product.hide_from_webshop = not product.hide_from_webshop
            product.save(update_fields=["hide_from_webshop", "updated_at"])
        return Response(
            {"is_active": product.is_active, "hide_from_webshop": product.hide_from_webshop}
        )

    @action(detail=True, methods=["get"])  # type: ignore[untyped-decorator]
    def changelog(self, request: Request, pk: int | None = None) -> Response:
        """Return audit trail for this product."""
        product = self.get_object()
        entries = product.changelog.select_related("user").all()[:50]
        return Response(ProductChangeLogSerializer(entries, many=True).data)

    @action(detail=True, methods=["get"], url_path="capacity-breakdown")  # type: ignore[untyped-decorator]
    def capacity_breakdown(self, request: Request, pk: int | None = None) -> Response:
        """Cap-lagen (dag/override/week/periode) voor de limieten-modal.

        Een variant-id resolvet in de service naar zijn capacity_root, zelfde
        gedrag als de availability-engine.
        """
        product = self.get_object()
        query = CapacityBreakdownQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        breakdown = get_capacity_breakdown(product, query.validated_data["date"], request.tenant)
        return Response(CapacityBreakdownSerializer(breakdown).data)

    @action(detail=True, methods=["put", "delete"], url_path="capacity-override")  # type: ignore[untyped-decorator]
    def capacity_override(self, request: Request, pk: int | None = None) -> Response:
        """Zet (PUT) of wis (DELETE) de dag-override op een fulfilment-datum.

        Schrijft via de gedeelde service (single source met de matrix-dag-POST,
        incl. activity-log) en geeft de verse breakdown terug zodat de modal
        de cijfers uit de server-response kan verversen.
        """
        product = self.get_object()
        if request.method == "DELETE":
            query = CapacityBreakdownQuerySerializer(data=request.query_params)
            query.is_valid(raise_exception=True)
            override_date = query.validated_data["date"]
            capacity: int | None = None
        else:
            payload = CapacityOverrideSerializer(data=request.data)
            payload.is_valid(raise_exception=True)
            override_date = payload.validated_data["date"]
            capacity = payload.validated_data["capacity"]
        set_daily_capacity_override(
            product, override_date, capacity, request.tenant, request.user, request=request
        )
        breakdown = get_capacity_breakdown(product, override_date, request.tenant)
        return Response(CapacityBreakdownSerializer(breakdown).data)


class ProductPriceToggleView(APIView):  # type: ignore[misc]
    """Toggle is_available on a ProductPrice."""

    permission_classes = [IsAuthenticated, RolePermission]
    required_role = TenantStaff.ROLE_BAKER

    def patch(self, request: Request, pk: int) -> Response:
        price = get_object_or_404(ProductPrice, pk=pk, product__tenant=request.tenant)
        price.is_available = not price.is_available
        price.save(update_fields=["is_available", "updated_at"])
        return Response({"is_available": price.is_available})


class ProductWebshopToggleView(APIView):  # type: ignore[misc]
    """Set all prices of a product to is_available=True or False."""

    permission_classes = [IsAuthenticated, RolePermission]
    required_role = TenantStaff.ROLE_BAKER

    def patch(self, request: Request, pk: int) -> Response:
        product = get_object_or_404(Product, pk=pk, tenant=request.tenant)
        show = request.data.get("show")
        if show is None:
            return Response(
                {"detail": "Field 'show' is required (true/false)."},
                status=400,
            )
        ProductPrice.objects.filter(product=product).update(is_available=show)
        product.save(update_fields=["updated_at"])
        return Response({"show": show})


def _voorraad_lagen(tenant: Any) -> dict[int, tuple[str, int, int]]:
    """De voorraadlagen van deze bakkerij, in bulk voor de hele serializer-run.

    Bewust over ALLE artikelen met de opt-in en niet over de queryset van dit
    verzoek: die is hier nog niet uitgevoerd, en het aantal voorraad-artikelen is
    van nature klein. Zo blijft de lijst-respons vrij van een N+1, net als bij de
    prijs-categorieen hierboven. Staat de bakkerij-vlag uit, dan nul queries.
    Varianten doen mee: elke variant met de opt-in heeft zijn eigen pot.
    """
    if not getattr(tenant, "voorraad_actief", False):
        return {}
    producten = list(Product.objects.filter(tenant=tenant, houd_voorraad=True))
    return bulk_stock_layers(producten, tenant)


def _capacity_limits_snapshot(product: Product) -> dict[str, Any]:
    """Snapshot van de limiet-lagen (vast/week/periodes/voorraad) voor de audit-delta."""
    return {
        "daily_capacity": product.daily_capacity,
        "weekly_capacity": product.weekly_capacity,
        "houd_voorraad": product.houd_voorraad,
        "period_limits": sorted(
            (pl.start_date.isoformat(), pl.end_date.isoformat(), pl.capacity)
            # tenant-unscoped: gescoopt via product-FK (product is tenant-gebonden)
            for pl in PeriodCapacityLimit.objects.filter(product=product)
        ),
    }


def _compute_changes(old: Product, validated_data: dict[str, Any]) -> dict[str, Any]:
    """Compute delta between old product state and new validated data."""
    changes: dict[str, Any] = {}
    tracked_fields = [
        "name",
        "sku",
        "description",
        "ingredients_text",
        "allergens",
        "weight_grams",
        "weight_display",
        "brievenbus_per_pakje",
        "retourneerbaar",
        "baking_reminder_enabled",
        "tip",
        "herkomst",
        "biologisch",
        "bio_landbouw",
        "meer_info_url",
        "tags",
        "is_active",
        "variant_name",
        "daily_capacity",
        "low_stock_threshold",
        "weekly_capacity",
        "hide_outside_availability",
        "hide_when_sold_out",
        "hide_from_webshop",
        "houd_voorraad",
        "is_boeking",
        "is_digitaal",
    ]
    for field in tracked_fields:
        if field in validated_data:
            old_val = getattr(old, field)
            new_val = validated_data[field]
            if old_val != new_val:
                changes[field] = {"old": str(old_val), "new": str(new_val)}
    return changes

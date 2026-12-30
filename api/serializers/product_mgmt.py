"""Serializers voor het backoffice product-management.

Authenticated CRUD op `Product`, `ProductOption`, `ProductPrice` en
`ProductChangeLog`. Voor de publieke shop-catalogus zie
``api/serializers/webshop_catalog.py``.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils import timezone
from django.utils.translation import gettext as _
from rest_framework import serializers

from api.serializers.product_capacity import (
    CapacityBreakdownQuerySerializer,
    CapacityBreakdownSerializer,
    CapacityLayerSerializer,
    CapacityOverrideSerializer,
    DailyCapacityOverrideSerializer,
    PeriodCapacityLimitSerializer,
    PoolBakSerializer,
    PoolDetailSerializer,
)
from api.serializers.product_gewichtkeuze import GewichtKeuzeMixin
from api.serializers.variant_mgmt import VariantSummarySerializer
from core.allergen_labels import allergeen_labels
from core.constants import MAX_PRODUCT_LEAD_DAYS
from kassa.models import ProductieSoort
from pricing.prefetched import build_price_list
from pricing.utils import price_excl_to_incl, quantize_for_display
from products.models import (
    PeriodCapacityLimit,
    PriceCategory,
    Product,
    ProductCategory,
    ProductChangeLog,
    ProductOption,
    ProductPrice,
    VatCategory,
)
from products.models.product import meer_info_url_fout
from products.services.kennis import (
    MAX_VRAGEN,
    kenmerken_voor,
    lege_sjabloonrijen,
    schoon_kenmerken,
    vragen_voor,
    zet_kenmerken,
    zet_vragen,
)
from products.services.massabalans_koppeling import koppeling_fout
from products.services.stock_layer import bulk_stock_layers
from products.services.stock_write import (
    HOOFDPRODUCT_MET_VARIANTEN,
    VOORRAAD_EERST_UIT,
    is_hoofdproduct_met_varianten,
    zet_voorraad_stand,
)
from sourcing.models import Supplier

__all__ = [
    "CapacityBreakdownQuerySerializer",
    "CapacityBreakdownSerializer",
    "CapacityLayerSerializer",
    "CapacityOverrideSerializer",
    "DailyCapacityOverrideSerializer",
    "PeriodCapacityLimitSerializer",
    "PoolBakSerializer",
    "PoolDetailSerializer",
    "ProductChangeLogSerializer",
    "ProductManagementSerializer",
    "ProductOptionSerializer",
    "ProductPriceManagementSerializer",
    "VariantSummarySerializer",
]


class ProductOptionSerializer(serializers.ModelSerializer[ProductOption]):  # type: ignore[misc]
    # Storage is 6-decimal excl (ADR-0006), display 2-decimal. DRF DecimalField
    # quantize't automatisch op decimal_places=2 voor output. required=False
    # behoudt het bestaande model-default gedrag (price_adjustment defaults to 0).
    price_adjustment = serializers.DecimalField(
        max_digits=12,
        decimal_places=2,
        required=False,
        default=Decimal("0.00"),
    )

    class Meta:
        model = ProductOption
        fields = ["id", "name", "price_adjustment", "is_active", "display_order"]


class ProductPriceManagementSerializer(serializers.ModelSerializer[ProductPrice]):  # type: ignore[misc]
    """Price with both incl/excl BTW calculated."""

    category_name = serializers.CharField(source="category.name", read_only=True)
    category_slug = serializers.CharField(source="category.slug", read_only=True)
    # Storage is 6-decimal excl (ADR-0006), display 2-decimal.
    price = serializers.DecimalField(max_digits=14, decimal_places=2)
    price_incl = serializers.SerializerMethodField()
    price_excl = serializers.SerializerMethodField()

    class Meta:
        model = ProductPrice
        fields = [
            "id",
            "category",
            "category_name",
            "category_slug",
            "price",
            "is_available",
            "price_incl",
            "price_excl",
        ]

    def _get_vat_rate(self, obj: ProductPrice) -> Decimal:
        """Get VAT rate from the product's vat_category."""
        if obj.product.vat_category:
            return obj.product.vat_category.rate
        return Decimal("0")

    def get_price_incl(self, obj: ProductPrice) -> str:
        """Price including VAT (canonical storage is excl)."""
        rate = self._get_vat_rate(obj)
        return str(price_excl_to_incl(obj.price, rate))

    def get_price_excl(self, obj: ProductPrice) -> str:
        """Price excluding VAT (canonical storage is excl, quantize naar display)."""
        return str(quantize_for_display(obj.price))


class ProductManagementSerializer(GewichtKeuzeMixin, serializers.ModelSerializer[Product]):  # type: ignore[misc]
    """Full product serializer for backoffice CRUD."""

    prices = serializers.SerializerMethodField()
    options = ProductOptionSerializer(many=True, read_only=True)
    variants = VariantSummarySerializer(many=True, read_only=True)
    allergen_labels = serializers.SerializerMethodField()
    price_per_kg = serializers.SerializerMethodField()
    # Hoeveel passen er in één brievenbuspakje (docs/features/verzenden-per-post.md);
    # leeg = past niet, 0 zou in de rekenregel "past niet" zijn en wordt hier geweigerd.
    brievenbus_per_pakje = serializers.IntegerField(
        min_value=1, max_value=99, allow_null=True, required=False
    )
    category_ids = serializers.PrimaryKeyRelatedField(
        source="categories",
        many=True,
        queryset=ProductCategory.objects.none(),
        required=False,
    )
    # "Geen btw" bestaat niet meer: een product zonder tarief is niet te bestellen
    # (zie _eis_btw_categorie). Het formulier stuurt het veld bij elke save mee, dus
    # allow_null=False sluit ook de bewerk-kant. De queryset wordt in __init__ op de
    # tenant gezet, net als category_ids; zonder request-context blijft hij leeg
    # (fail-closed, naast de guard in validate_vat_category).
    vat_category = serializers.PrimaryKeyRelatedField(
        queryset=VatCategory.objects.none(),
        required=False,
        allow_null=False,
    )
    # Herkomst op de openbare pagina; queryset per tenant in __init__ (fail-closed: leeg).
    supplier = serializers.PrimaryKeyRelatedField(
        queryset=Supplier.objects.none(), required=False, allow_null=True
    )
    # Productkennis (products/services/kennis.py); lezen via to_representation.
    kenmerken = serializers.ListField(
        child=serializers.DictField(child=serializers.CharField(allow_blank=True)),
        required=False,
        write_only=True,
        max_length=60,
    )
    # Receptkoppeling (products/services/receptkoppeling.py); queryset per tenant in __init__.
    producten_in_recept = serializers.PrimaryKeyRelatedField(
        many=True, queryset=Product.objects.none(), required=False
    )
    vragen = serializers.ListField(
        child=serializers.DictField(child=serializers.CharField(allow_blank=True)),
        required=False,
        write_only=True,
        max_length=30,
    )
    recipe_name = serializers.CharField(source="recipe.name", read_only=True, default=None)
    massabalans_ingredient_naam = serializers.CharField(
        source="massabalans_ingredient.name", read_only=True, default=None
    )
    is_recipe_stale = serializers.SerializerMethodField()
    declaratie_mist = serializers.ListField(read_only=True)  # codes; het scherm vertaalt (1a)
    # Recept per batch (eigen recept, of dat van de ouder bij een variant): dan vraagt het
    # productscherm "stuks per batch" (PLAN_RECEPT_STUK_OF_BATCH deel A).
    recept_per_batch = serializers.SerializerMethodField()
    # Bij receptversies volgen gewicht en stuks per batch het recept (alleen-lezen, 6 dec 2026).
    volgt_recept = serializers.SerializerMethodField()
    # Custom_text_fee: storage is 6-decimal excl (ADR-0006), display 2-decimal.
    # DRF DecimalField quantize't automatisch op decimal_places=2 voor output;
    # input accepteert 2-decimaal van klant. Andere prijs-velden (price,
    # price_adjustment) volgen in COMMIT_05 via service-laag refactor.
    custom_text_fee = serializers.DecimalField(
        max_digits=10,
        decimal_places=2,
        required=False,
        allow_null=True,
    )
    period_limits = PeriodCapacityLimitSerializer(many=True, required=False)
    # Toekomstige dag-overrides (matrix-caps), read-only: gevoed door de
    # gefilterde prefetch van de viewset (to_attr future_capacity_overrides).
    capacity_overrides = serializers.SerializerMethodField()
    # Effectieve alleen-kassa-status (eigen vlag OF een categorie-vlag, OR-regel).
    # Read-only computed: de lijst/quickview toont hiermee de status-stip zonder
    # client-side categorie-lookup. Leest uit de bestaande categories-prefetch.
    kassa_only = serializers.SerializerMethodField()
    # Voorraad: EEN veld in, twee getallen uit. "Op voorraad" (write) zet de
    # opt-in en het ijkpunt in dezelfde handeling; de twee read-velden voeden de
    # regel "2 van 5 nog beschikbaar". Altijd server-berekend, nooit uit de
    # client. De lagen komen via de context binnen (bulk, geen N+1 in de lijst).
    voorraad_stand = serializers.IntegerField(write_only=True, required=False, min_value=0)
    voorraad_totaal = serializers.SerializerMethodField()
    voorraad_beschikbaar = serializers.SerializerMethodField()

    class Meta:
        model = Product
        fields = [
            "id",
            "name",
            "sku",
            "slug",
            "description",
            "short_description",
            "ingredients_text",
            "allergens",
            "allergen_labels",
            "weight_grams",
            "weight_display",
            "brievenbus_per_pakje",
            "retourneerbaar",
            "baking_reminder_enabled",
            "tip",
            "herkomst",
            "supplier",
            "gebruik",
            "waarom_de_bakker",
            "kenmerken",
            "vragen",
            "producten_in_recept",
            "biologisch",
            "bio_landbouw",
            "meer_info_url",
            "tags",
            "is_active",
            "is_featured",
            "is_new_until",
            "allows_custom_text",
            "custom_text_fee",
            "custom_text_max_chars",
            "is_archived",
            "parent",
            "variant_name",
            "display_order",
            "recipe",
            "recipe_name",
            "recipe_synced_at",
            "is_recipe_stale",
            "declaratie_mist",
            "recept_per_batch",
            "volgt_recept",
            "stuks_per_batch",
            "vat_category",
            "prices",
            "options",
            "variants",
            "price_per_kg",
            "category_ids",
            "image",
            "image_secondary",
            "available_from",
            "available_until",
            "available_days",
            "min_order_cutoff_days",
            "daily_capacity",
            "low_stock_threshold",
            "weekly_capacity",
            "hide_outside_availability",
            "hide_when_sold_out",
            "hide_from_webshop",
            "kassa_only",
            "productie_soort",
            "gang",
            "is_boeking",
            "is_digitaal",
            "download_bestand",
            "houd_voorraad",
            "massabalans_ingredient",
            "massabalans_ingredient_naam",
            "voorraad_stand",
            "gewicht_keuze",
            "voorraad_totaal",
            "voorraad_beschikbaar",
            "period_limits",
            "capacity_overrides",
            "exclude_from_production",
            # Nutrition (per 100g snapshot from recipe calculation)
            "energy_kj",
            "fat",
            "saturated_fat",
            "carbohydrates",
            "sugars",
            "protein",
            "salt",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["is_archived", "slug", "created_at", "updated_at"]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        request = self.context.get("request")
        if request and hasattr(request, "tenant"):
            t = request.tenant
            self.fields["category_ids"].child_relation.queryset = (
                ProductCategory.objects.for_tenant(t)
            )
            self.fields["vat_category"].queryset = VatCategory.objects.for_tenant(t)
            self.fields["supplier"].queryset = Supplier.objects.for_tenant(t).filter(is_active=True)
            self.fields["productie_soort"].queryset = ProductieSoort.objects.for_tenant(t)
            self.fields["producten_in_recept"].child_relation.queryset = Product.objects.for_tenant(
                t
            ).filter(is_digitaal=False)
        # De lijst toont geen receptkoppeling: dat zou een query per product kosten.
        if getattr(self.context.get("view"), "action", None) == "list":
            self.fields.pop("producten_in_recept", None)

    def get_capacity_overrides(self, obj: Product) -> list[dict[str, Any]]:
        """Dag-overrides vanaf vandaag, gesorteerd op datum.

        Leest de gefilterde viewset-prefetch (``future_capacity_overrides``);
        valt terug op een losse query voor paden zonder die prefetch (create-
        respons). Nul is een aantal: capacity 0 komt gewoon door.
        """
        prefetched = getattr(obj, "future_capacity_overrides", None)
        if prefetched is None:
            prefetched = obj.capacity_overrides.filter(
                tenant_id=obj.tenant_id, date__gte=timezone.localdate()
            ).order_by("date")
        result: list[dict[str, Any]] = DailyCapacityOverrideSerializer(prefetched, many=True).data
        return result

    def get_kassa_only(self, obj: Product) -> bool:
        """Effectief alleen-kassa: eigen vlag OF (een van) de categorie-vlaggen.

        Leest via ``obj.categories.all()`` zodat de viewset-prefetch hergebruikt
        wordt (geen N+1 in de lijst).
        """
        if obj.hide_from_webshop:
            return True
        return any(c.hide_products_from_webshop for c in obj.categories.all())

    def _voorraad_laag(self, obj: Product) -> tuple[str, int, int] | None:
        """De voorraadlaag van dit artikel uit de bulk-context, of None.

        Elk product met de opt-in heeft zijn eigen pot, een variant ook (sinds
        28 sep 2026). Een hoofdproduct met varianten heeft er geen.
        """
        lagen: dict[int, tuple[str, int, int]] = self.context.get("voorraad_lagen", {})
        return lagen.get(obj.pk)

    def get_voorraad_totaal(self, obj: Product) -> int | None:
        """Wat er volgens het systeem op de plank ligt (ijkpunt plus inleg)."""
        laag = self._voorraad_laag(obj)
        return None if laag is None else laag[1]

    def get_voorraad_beschikbaar(self, obj: Product) -> int | None:
        """Wat daarvan nog vrij is. Mag negatief zijn: de balie verkoopt door."""
        laag = self._voorraad_laag(obj)
        return None if laag is None else laag[1] - laag[2]

    def validate_min_order_cutoff_days(self, value: int | None) -> int | None:
        """Besteltijd-ondergrens: leeg = volgt algemeen, anders 0..cap."""
        if value is None:
            return None
        if value < 0 or value > MAX_PRODUCT_LEAD_DAYS:
            raise serializers.ValidationError(
                _("Besteltijd-ondergrens moet tussen 0 en %(max)s dagen liggen.")
                % {"max": MAX_PRODUCT_LEAD_DAYS}
            )
        return value

    def validate_weekly_capacity(self, value: int | None) -> int | None:
        """Weeklimiet: leeg = onbeperkt, anders minimaal 1."""
        if value is not None and value < 1:
            raise serializers.ValidationError(_("Weeklimiet moet minimaal 1 zijn, of leeg."))
        return value

    def validate_meer_info_url(self, value: str) -> str:
        value = value.strip()
        fout = meer_info_url_fout(value)
        if fout:
            raise serializers.ValidationError(fout)
        return value

    def validate_short_description(self, value: str) -> str:
        return value.strip()

    def validate_description(self, value: str) -> str:
        return value.strip()

    def validate_sku(self, value: str) -> str:
        """Voordeur voor unique_tenant_sku: een dubbele SKU wordt een nette 400.

        Zonder deze check viel de IntegrityError door tot een 500. Leeg mag:
        dan maakt Product.save() zelf een SKU aan.
        """
        value = value.strip()
        if not value:
            return value
        request = self.context.get("request")
        if request is None or not hasattr(request, "tenant"):
            raise serializers.ValidationError(
                _("De bakkerij ontbreekt, daardoor kan de SKU niet worden gecontroleerd.")
            )
        bestaand = Product.objects.for_tenant(request.tenant).filter(sku=value)
        if self.instance is not None:
            bestaand = bestaand.exclude(pk=self.instance.pk)
        if bestaand.exists():
            raise serializers.ValidationError(
                _(
                    "Deze SKU is al in gebruik bij een ander product. Kies een andere of laat hem leeg."
                )
            )
        return value

    def validate_parent(self, value: Product | None) -> Product | None:
        """Tenant-guard: een variant mag alleen onder een parent van de eigen tenant.

        Fail-closed (ADR-0002): zonder deze check kan een cross-tenant parent_id
        een prijslek veroorzaken via de resolve_price-fallback (zie COMMIT_2).
        """
        if value is None:
            return value
        request = self.context.get("request")
        if request is None or not hasattr(request, "tenant"):
            raise serializers.ValidationError(
                _(
                    "De bakkerij ontbreekt, daardoor kan het bovenliggende product niet worden gecontroleerd."
                )
            )
        if value.tenant_id != request.tenant.id:
            raise serializers.ValidationError(_("Parent-product hoort niet bij deze bakkerij."))
        if value.houd_voorraad:
            # Voordeur: anders ontstaat een hoofdproduct met varianten dat zelf
            # voorraad houdt, en die telling klopt dan voor geen enkele zak.
            raise serializers.ValidationError(VOORRAAD_EERST_UIT)
        return value

    def validate_recipe(self, value: Any) -> Any:
        """Tenant-guard: een product mag alleen aan een recept van de eigen tenant.

        Fail-closed (ADR-0002), spiegelt ``validate_parent``: DRF geeft dit
        schrijfbare FK-veld impliciet ``Recipe.objects`` (alle tenants), dus
        zonder deze check kan een cross-tenant recipe_id het recept en de
        nutrition-snapshot van een andere bakkerij lekken.
        """
        if value is None:
            return value
        request = self.context.get("request")
        if request is None or not hasattr(request, "tenant"):
            raise serializers.ValidationError(
                _("De bakkerij ontbreekt, daardoor kan het recept niet worden gecontroleerd.")
            )
        if value.tenant_id != request.tenant.id:
            raise serializers.ValidationError(_("Recept hoort niet bij deze bakkerij."))
        return value

    def validate_kenmerken(self, value: list[dict[str, str]]) -> list[dict[str, str]]:
        try:
            schoon_kenmerken(value)
        except DjangoValidationError as fout:
            raise serializers.ValidationError(fout.message_dict["kenmerken"]) from fout
        return value

    def validate_vragen(self, value: list[dict[str, str]]) -> list[dict[str, str]]:
        """Vooraf controleren, zodat een fout nooit na een half opgeslagen product komt."""
        volledig = [
            v
            for v in value
            if str(v.get("vraag", "")).strip() and str(v.get("antwoord", "")).strip()
        ]
        if len(volledig) > MAX_VRAGEN:
            raise serializers.ValidationError(_("Maximaal %(max)s vragen.") % {"max": MAX_VRAGEN})
        return value

    def to_representation(self, instance: Product) -> dict[str, Any]:
        data: dict[str, Any] = super().to_representation(instance)
        # Alleen bij een enkel product: in de lijst zou dit 2 queries per product kosten.
        if getattr(self.context.get("view"), "action", None) != "list":
            data["kenmerken"] = kenmerken_voor(instance) + lege_sjabloonrijen(instance)
            data["vragen"] = vragen_voor(instance)
        return data

    def validate_supplier(self, value: Any) -> Any:
        """Tenant-guard: alleen een leverancier van de eigen bakkerij (fail-closed)."""
        if value is None:
            return value
        request = self.context.get("request")
        if request is None or not hasattr(request, "tenant"):
            raise serializers.ValidationError(
                _("De bakkerij ontbreekt, daardoor kan de leverancier niet worden gecontroleerd.")
            )
        if value.tenant_id != request.tenant.id:
            raise serializers.ValidationError(_("Leverancier hoort niet bij deze bakkerij."))
        return value

    def validate_vat_category(self, value: Any) -> Any:
        """Tenant-guard: een product mag alleen een btw-categorie van de eigen tenant.

        Fail-closed (ADR-0002), spiegelt ``validate_parent``: zonder deze check
        kan een cross-tenant vat_category_id worden gekoppeld.
        """
        if value is None:
            return value
        request = self.context.get("request")
        if request is None or not hasattr(request, "tenant"):
            raise serializers.ValidationError(
                _("De bakkerij ontbreekt, daardoor kan de btw-categorie niet worden gecontroleerd.")
            )
        if value.tenant_id != request.tenant.id:
            raise serializers.ValidationError(_("Btw-categorie hoort niet bij deze bakkerij."))
        return value

    # NB: single-field validatie voor weight_grams en display_order zit al op
    # veld-niveau: beide zijn PositiveIntegerField -> DRF IntegerField(min_value=0),
    # dus negatieve waarden geven een 400 zonder eigen validate-methode. Een
    # eigen validator zou dode code zijn (veld-validatie faalt eerder).

    def get_prices(self, obj: Product) -> list[dict[str, Any]]:
        """Build price list for all active categories, including derived prices.

        Dunne aanroep van de prefetch-bewuste helper in de pricing-laag
        (`pricing.prefetched.build_price_list`): geen query per ontbrekende
        prijs, output identiek aan de oude resolve_price-route.
        """
        request = self.context.get("request")
        if not request or not hasattr(request, "tenant"):
            return []

        vat_rate = obj.vat_category.rate if obj.vat_category else Decimal("0")

        # Lees de actieve categorieen uit de context (gezet door de viewset) om
        # N+1 te voorkomen bij het serializen van veel producten/varianten; bij
        # losse instantiatie zonder context valt het terug op een query.
        all_categories = self.context.get("active_categories")
        if all_categories is None:
            all_categories = list(
                PriceCategory.objects.for_tenant(request.tenant)
                .filter(is_active=True)
                .select_related("source_category")
                .order_by("display_order")
            )

        return build_price_list(obj, all_categories, vat_rate)

    def get_is_recipe_stale(self, obj: Product) -> bool:
        """Tijdregel, daarna alleen echte achterstand, ook in de lijst (poort d21ce270d, laag 2)."""
        annotated = getattr(obj, "_is_recipe_stale", None)
        stale = bool(annotated) if annotated is not None else obj.is_recipe_stale
        return stale and obj.echte_sync_achterstand

    def get_recept_per_batch(self, obj: Product) -> dict[str, int] | None:
        """``{"aantal": <stuks van het recept>}`` als het recept per batch werkt, anders None."""
        recept = obj.recipe
        if recept is None and obj.parent_id and obj.parent is not None:
            recept = obj.parent.recipe
        if recept is None or not recept.batch_invoer:
            return None
        return {"aantal": recept.default_quantity}

    def get_volgt_recept(self, obj: Product) -> bool:
        """Gewicht en stuks per batch volgen de receptversie: het scherm toont ze alleen-lezen."""
        from recipes.services.productgewicht import volgt_receptversie

        request = self.context.get("request")
        return volgt_receptversie(obj, getattr(request, "tenant", None))

    def _weiger_receptgetallen_buiten_proef(self, attrs: dict[str, Any]) -> None:
        """Gewicht en stuks per batch wijzigen alleen in een proef van het recept.

        Alleen bij een bestaand product dat het recept volgt (``volgt_receptversie``) en alleen
        als het getal anders is dan wat er staat: het productscherm stuurt ze altijd mee.
        """
        from recipes.services.productgewicht import volgt_recept_melding, volgt_receptversie

        if self.instance is None or not volgt_receptversie(self.instance):
            return
        if "recipe" in attrs and attrs["recipe"] is None and not self.instance.parent_id:
            # Ontkoppelen en een eigen gewicht typen in één keer: na opslaan volgt het product
            # geen recept meer (klikproef 11 dec 2026, punt 11).
            return
        fouten = {
            veld: volgt_recept_melding()
            for veld in ("weight_grams", "stuks_per_batch")
            if veld in attrs and attrs[veld] != getattr(self.instance, veld)
        }
        if fouten:
            raise serializers.ValidationError(fouten)

    def get_allergen_labels(self, obj: Product) -> list[str]:
        return allergeen_labels(obj.allergens)

    def get_price_per_kg(self, obj: Product) -> str | None:
        if not obj.weight_grams:
            return None
        price = self._default_price(obj)
        if price is None:
            return None
        return str((price / (Decimal(obj.weight_grams) / 1000)).quantize(Decimal("0.01")))

    def _default_price(self, obj: Product) -> Decimal | None:
        """Default-categorie prijs uit de geprefetchte prices (geen N+1).

        Spiegelt ``Product.get_default_price`` (negeert ``is_available`` voor
        display) maar leest ``obj.prices.all()`` uit de prefetch i.p.v. een
        ``.filter()`` per product. De default-categorie komt uit de context
        (gezet door de viewset); bij losse instantiatie zonder context valt het
        terug op de model-methode (1 query).
        """
        default_cat = self.context.get("default_category")
        if default_cat is None:
            return obj.get_default_price()
        for pp in obj.prices.all():
            if pp.category_id == default_cat.pk:
                return pp.price
        return None

    def validate_custom_text_max_chars(self, value: int | None) -> int | None:
        """Single-field check: per-product override moet binnen 1-500 vallen.

        None betekent 'gebruik tenant-default' en is altijd geldig.
        """
        if value is None:
            return value
        if value < 1 or value > 500:
            raise serializers.ValidationError(
                _(
                    "Maximum tekens moet tussen 1 en 500 liggen, of leeg "
                    "(dan geldt de standaard van de bakkerij)."
                )
            )
        return value

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        daily_cap = attrs.get("daily_capacity", getattr(self.instance, "daily_capacity", None))
        weekly_cap = attrs.get("weekly_capacity", getattr(self.instance, "weekly_capacity", None))
        threshold = attrs.get(
            "low_stock_threshold", getattr(self.instance, "low_stock_threshold", 3)
        )
        caps = [c for c in (daily_cap, weekly_cap) if c is not None]
        if caps and threshold is not None and threshold > min(caps):
            raise serializers.ValidationError(
                {
                    "low_stock_threshold": (
                        _("Drempel mag niet hoger zijn dan de kleinste limiet (dag of week).")
                    )
                }
            )

        # Cross-field check voor tekst-op-product (ADR-0002 Regel 2, UX-laag).
        # De effective state wordt gecheckt (attrs + instance) zodat partial
        # updates via PATCH ook consistent blijven. Service heeft zijn eigen
        # fail-closed check in products/services/custom_text.py.
        allows_custom_text = attrs.get(
            "allows_custom_text", getattr(self.instance, "allows_custom_text", False)
        )
        custom_text_fee = attrs.get(
            "custom_text_fee", getattr(self.instance, "custom_text_fee", None)
        )
        if not allows_custom_text and custom_text_fee is not None:
            raise serializers.ValidationError(
                {
                    "custom_text_fee": (
                        _("Meerprijs kan alleen ingesteld zijn als 'tekst toegestaan' aan staat.")
                    )
                }
            )

        self._weiger_voorraad_op_hoofdproduct(attrs)
        self._weiger_voorraad_zonder_stand(attrs)
        self._weiger_bio_zonder_herkomst(attrs)
        self._weiger_digitaal_met_varianten(attrs)
        self._weiger_receptproducten_zonder_recept(attrs)
        self._weiger_receptgetallen_buiten_proef(attrs)
        self._eis_gewicht_bij_koppelen(attrs)
        self._eis_gewicht_keuze(attrs)
        self._eis_btw_categorie(attrs)
        tenant_id = getattr(self.instance, "tenant_id", None) or self.context["request"].tenant.id
        if fout := koppeling_fout(attrs, self.instance, tenant_id):
            raise serializers.ValidationError({"massabalans_ingredient": fout})
        return attrs

    def _weiger_receptproducten_zonder_recept(self, attrs: dict[str, Any]) -> None:
        """Alleen een recept (digitaal product) heeft producten die erin zitten."""
        digitaal = attrs.get("is_digitaal", getattr(self.instance, "is_digitaal", False))
        if attrs.get("producten_in_recept") and not digitaal:
            raise serializers.ValidationError(
                {"producten_in_recept": _("Alleen een recept (digitaal product) heeft producten.")}
            )

    def _eis_btw_categorie(self, attrs: dict[str, Any]) -> None:
        """Een nieuw product komt er niet zonder btw-categorie in.

        ``orders.services.order_create._get_product`` kapt een bestelling fail-closed
        af op een product zonder ``vat_category``; die fout landde tot nu toe bij de
        klant in de kassa in plaats van bij de bakker in het formulier (een tweede winkel,
        12 recept-pdf's, 23 oktober 2026). Het veld zelf staat op ``allow_null=False``,
        dus een expliciete "geen btw" wordt ook bij een PATCH geweigerd; hier wordt
        alleen het weglaten bij create afgevangen. Een variant zonder eigen keuze erft
        het tarief van het hoofdproduct, net als bij de catalogus-import.
        """
        if self.instance is not None:
            return
        if attrs.get("vat_category") is not None:
            return
        parent = attrs.get("parent")
        if parent is not None and parent.vat_category is not None:
            attrs["vat_category"] = parent.vat_category
            return
        raise serializers.ValidationError(
            {"vat_category": _("Kies een btw-categorie; zonder tarief kan niemand dit bestellen.")}
        )

    def _weiger_digitaal_met_varianten(self, attrs: dict[str, Any]) -> None:
        """Een digitaal product is één pdf: geen variant en geen hoofdproduct met varianten."""
        digitaal = attrs.get("is_digitaal", getattr(self.instance, "is_digitaal", False))
        if not digitaal:
            return
        parent = attrs.get("parent", getattr(self.instance, "parent", None))
        heeft_varianten = self.instance is not None and self.instance.variants.exists()
        if parent is not None or heeft_varianten:
            raise serializers.ValidationError(
                {"is_digitaal": _("Een digitaal product kan geen varianten hebben.")}
            )

    def _weiger_bio_zonder_herkomst(self, attrs: dict[str, Any]) -> None:
        """Het EU-biologo mag niet zonder de herkomst van de landbouwgrondstoffen.

        Verordening (EU) 2018/848, art. 32: biologisch aan vraagt om een keuze. Effectieve
        stand (attrs + instance), zodat een PATCH met alleen de vlag ook klopt.
        """
        biologisch = attrs.get("biologisch", getattr(self.instance, "biologisch", False))
        landbouw = attrs.get("bio_landbouw", getattr(self.instance, "bio_landbouw", ""))
        if biologisch and not landbouw:
            raise serializers.ValidationError(
                {"bio_landbouw": _("Kies waar de grondstoffen geteeld zijn (NL, EU of niet-EU).")}
            )

    def _weiger_voorraad_op_hoofdproduct(self, attrs: dict[str, Any]) -> None:
        """Voorraad hoort bij de variant die verkocht wordt, niet bij het hoofdproduct.

        Buitendeur (nette 400) voor de regel die ``zet_voorraad_stand`` ook als
        vangnet afdwingt. Alleen AANzetten (of een stand meesturen) wordt geweigerd:
        het formulier stuurt de vlag altijd mee, en een oud hoofdproduct met de vlag
        al aan moet opslaanbaar blijven (en de vlag uit kunnen zetten).
        """
        if self.instance is None:
            self._weiger_nieuwe_voorraad_variant(attrs)
            return
        # Een voorraad-variant die weer actief wordt telt als aanzetten.
        heractiveert = (
            self.instance.parent_id is not None
            and attrs.get("is_active")
            and not self.instance.is_active
            and self.instance.houd_voorraad
        )
        zet_aan = (attrs.get("houd_voorraad") and not self.instance.houd_voorraad) or heractiveert
        if not zet_aan and attrs.get("voorraad_stand") is None:
            return
        if heractiveert and not attrs.get("houd_voorraad", True):
            return
        if is_hoofdproduct_met_varianten(self.instance):
            raise serializers.ValidationError({"houd_voorraad": HOOFDPRODUCT_MET_VARIANTEN})
        if zet_aan:
            from products.services.bestelbaar import los_in_vaste_bestelling

            melding = los_in_vaste_bestelling(self.instance)
            if melding is not None:
                raise serializers.ValidationError({"houd_voorraad": melding})

    @staticmethod
    def _weiger_nieuwe_voorraad_variant(attrs: dict[str, Any]) -> None:
        """Nieuwe variant die meteen voorraad houdt: dezelfde afspraak-check als aanzetten."""
        parent = attrs.get("parent")
        if parent is None or not attrs.get("houd_voorraad"):
            return
        from products.services.bestelbaar import (
            HOOFDPRODUCT_IN_VASTE_BESTELLING,
            staat_los_in_afspraak,
        )

        if staat_los_in_afspraak(parent.tenant, parent.pk):
            melding = HOOFDPRODUCT_IN_VASTE_BESTELLING.format(naam=parent.name)
            raise serializers.ValidationError({"houd_voorraad": melding})

    def _weiger_voorraad_zonder_stand(self, attrs: dict[str, Any]) -> None:
        """De opt-in mag nooit aan zonder dat er ooit een stand is gezet.

        Een artikel met de vlag aan en zonder ijkpunt staat op nul (of negatief,
        als er verkoop-historie is) en verdwijnt stil uit de winkel. Fail-closed is
        daar juist, maar het mag niet per ongeluk gebeuren, dus de voordeur weigert
        de combinatie in plaats van 'm te laten ontstaan. Zet het artikel de vlag
        AAN in dit verzoek, dan moet er een stand bij; stond hij al aan met een
        ijkpunt, dan verandert er niets.
        """
        if "houd_voorraad" not in attrs or not attrs["houd_voorraad"]:
            return
        if attrs.get("voorraad_stand") is not None:
            return
        instance = self.instance
        if instance is not None and instance.houd_voorraad and instance.stock_corrections.exists():
            return
        raise serializers.ValidationError(
            {
                "voorraad_stand": (
                    _(
                        "Vul in hoeveel er nu op voorraad ligt; zonder beginstand "
                        "zou het artikel meteen als uitverkocht in de winkel staan."
                    )
                )
            }
        )

    def create(self, validated_data: dict[str, Any]) -> Product:
        period_limits = validated_data.pop("period_limits", None)
        stand = validated_data.pop("voorraad_stand", None)
        kenmerken = validated_data.pop("kenmerken", None)
        vragen = validated_data.pop("vragen", None)
        keuze = validated_data.pop("gewicht_keuze", None)
        getallen = self._neem_productgetallen(validated_data)
        product: Product = super().create(validated_data)
        self._zet_productgetallen(product, getallen)
        if product.recipe_id is not None or product.parent_id is not None:
            self._kies_hele_batches(product)
        self._kies_gewicht(product, keuze)
        self._zet_kennis(product, kenmerken, vragen)
        if period_limits is not None:
            self._sync_period_limits(product, period_limits)
        self._zet_voorraad(product, stand)
        self._leg_declaratie_vast(product)
        return product

    def update(self, instance: Product, validated_data: dict[str, Any]) -> Product:
        period_limits = validated_data.pop("period_limits", None)
        stand = validated_data.pop("voorraad_stand", None)
        kenmerken = validated_data.pop("kenmerken", None)
        vragen = validated_data.pop("vragen", None)
        keuze = validated_data.pop("gewicht_keuze", None)
        getallen = self._neem_productgetallen(validated_data)
        koppeling = (instance.recipe_id, instance.parent_id)
        oude_tekst = instance.ingredients_text
        product: Product = super().update(instance, validated_data)
        self._zet_productgetallen(product, getallen)
        if (product.recipe_id, product.parent_id) != koppeling:
            self._kies_hele_batches(product)
        self._kies_gewicht(product, keuze)
        self._zet_kennis(product, kenmerken, vragen)
        if period_limits is not None:
            self._sync_period_limits(product, period_limits)
        self._zet_voorraad(product, stand)
        self._leg_declaratie_vast(product, oude_tekst)
        return product

    @staticmethod
    def _leg_declaratie_vast(product: Product, oude_tekst: str | None = None) -> None:
        """Knoptekst volgt het recept (koude blik 4d75c0e1a, H1); zie ``leg_declaratie_vast``."""
        from recipes.services.sync_products import leg_declaratie_vast

        leg_declaratie_vast(product, oude_tekst)

    @staticmethod
    def _neem_productgetallen(validated_data: dict[str, Any]) -> dict[str, Any]:
        """Gewicht en stuks per batch gaan niet via het model maar via de service (R11d)."""
        return {
            veld: validated_data.pop(veld)
            for veld in ("weight_grams", "stuks_per_batch")
            if veld in validated_data
        }

    def _zet_productgetallen(self, product: Product, getallen: dict[str, Any]) -> None:
        """V-batch: stuks per batch gewijzigd -> de batch blijft, het productgewicht volgt."""
        from recipes.services.productgewicht import zet_productgetallen

        if getallen:
            request = self.context.get("request")
            zet_productgetallen(
                product, actor=getattr(request, "user", None), request=request, **getallen
            )

    def _kies_hele_batches(self, product: Product) -> None:
        """Gekoppeld of ontkoppeld: de keuze hele batches één keer vastleggen (R14a). Geen
        afgeleid gewicht: per stuk vraagt ``_eis_gewicht_bij_koppelen`` erom (productowner 9 dec, 1a).
        """
        from recipes.services.productgewicht import bij_koppelen

        request = self.context.get("request")
        bij_koppelen(product, actor=getattr(request, "user", None), request=request)

    @staticmethod
    def _zet_kennis(
        product: Product,
        kenmerken: list[dict[str, str]] | None,
        vragen: list[dict[str, str]] | None,
    ) -> None:
        """Kenmerken en vragen alleen vervangen als ze meegestuurd zijn."""
        if kenmerken is not None:
            zet_kenmerken(product, kenmerken)
        if vragen is not None:
            zet_vragen(product, vragen)

    def _zet_voorraad(self, product: Product, stand: int | None) -> None:
        """Laat "Op voorraad" door de service lopen (opt-in plus ijkpunt in een).

        De service is idempotent: staat de vlag al aan en klopt het getal, dan
        gebeurt er niets. Zonder die grendel zou elke keer opslaan een vers
        ijkpunt boeken en het telvenster opschuiven.
        """
        request = self.context.get("request")
        if stand is not None:
            zet_voorraad_stand(
                tenant=product.tenant,
                product=product,
                stand=stand,
                actor=getattr(request, "user", None),
                request=request,
            )
        self._ververs_voorraad_laag(product)

    def _ververs_voorraad_laag(self, product: Product) -> None:
        """Herbereken de laag van DIT artikel voor de respons.

        De bulk-context is opgebouwd voordat de schrijfactie liep en is nu oud;
        het formulier moet meteen de nieuwe stand terugkrijgen. Alleen dit ene
        artikel, dus geen bulk-kosten op het schrijfpad.
        """
        lagen = dict(self.context.get("voorraad_lagen", {}))
        lagen.pop(product.pk, None)
        lagen.update(bulk_stock_layers([product], product.tenant))
        self.context["voorraad_lagen"] = lagen

    def _sync_period_limits(self, product: Product, items: list[dict[str, Any]]) -> None:
        """Create/update/delete de eenmalige bereik-limieten van *product*.

        Tenant- en product-scoped: alleen rijen van dit product worden geraakt.
        Een meegestuurd ``id`` dat niet bij dit product hoort (bv. cross-tenant)
        valt niet in ``existing`` en wordt als nieuwe rij behandeld, nooit als
        wijziging van een vreemde rij.
        """
        # tenant-unscoped: gescoopt via product-FK (product is tenant-gebonden)
        existing = {pl.pk: pl for pl in PeriodCapacityLimit.objects.filter(product=product)}
        seen_ids: set[int] = set()
        for item in items:
            pl_id = item.get("id")
            if pl_id is not None and pl_id in existing:
                pl = existing[pl_id]
                pl.start_date = item["start_date"]
                pl.end_date = item["end_date"]
                pl.capacity = item["capacity"]
                pl.save(update_fields=["start_date", "end_date", "capacity", "updated_at"])
                seen_ids.add(pl_id)
            else:
                PeriodCapacityLimit.objects.create(
                    product=product,
                    tenant=product.tenant,
                    start_date=item["start_date"],
                    end_date=item["end_date"],
                    capacity=item["capacity"],
                )
        for pl_id, pl in existing.items():
            if pl_id not in seen_ids:
                pl.delete()


class ProductChangeLogSerializer(serializers.ModelSerializer[ProductChangeLog]):  # type: ignore[misc]
    user_name = serializers.SerializerMethodField()

    class Meta:
        model = ProductChangeLog
        fields = ["id", "action", "changes", "user_name", "created_at"]

    def get_user_name(self, obj: ProductChangeLog) -> str:
        if obj.user:
            full = obj.user.get_full_name()
            return full if full else obj.user.username
        return ""

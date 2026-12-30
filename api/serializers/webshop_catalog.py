"""Serializers voor de publieke shop-catalogus.

Productlijst, productdetail, categorieën, pickup-locaties, varianten en opties
zoals de webshop ze ophaalt. Alle classes zijn read-only voor de bezoeker
(``AllowAny`` endpoints met ratelimit). Voor backoffice product-mgmt zie
``api/serializers/product_mgmt.py``.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from django.urls import reverse
from rest_framework import serializers

from core.allergen_labels import allergeen_labels
from orders.models import PickupLocation
from orders.services.cutoff import is_pickup_date_too_early
from pricing.utils import price_excl_to_incl, quantize_for_display
from products.models import PriceCategory, Product, ProductCategory, ProductOption
from products.services.naam_afbreken import naam_met_afbreekpunten
from shop.services.winkel_toegang import canonieke_basis_voor_tenant


def levertijd_haalbaar(product: Product, context: Mapping[str, Any]) -> bool:
    """Of *product* op de datum uit de context kan: kalender plus eigen besteltijd.

    Gedeeld door het hoofdproduct en elke variant (een variant heeft een eigen
    levertijd, bv. 7 dagen op bestelling). Zonder datum: altijd True.
    """
    check_date = context.get("date")
    if check_date is None or product.boeking_effectief:
        return True
    if not product.is_available_on(check_date):
        return False
    product_min = product.effective_min_order_cutoff_days()
    cutoff = context.get("cutoff")
    now = context.get("now")
    if product_min is None or cutoff is None or now is None:
        # Geen eigen ondergrens of geen cutoff-context: kalender-check leidend
        # (de algemene besteltijd zit al in de datumkiezer).
        return True
    return not is_pickup_date_too_early(
        check_date, now, cutoff.cutoff_time, cutoff.order_cutoff_days, product_min
    )


def availability_payload(info: Any) -> dict[str, Any]:
    """De cap-velden die de webshop per product of variant krijgt."""
    return {
        "available": info.available,
        "capacity": info.capacity,
        "low_stock": info.low_stock,
        "sold_out": info.is_sold_out,
    }


def familie_uitverkocht(variant_ids: Iterable[int], avail_map: Mapping[int, Any]) -> bool:
    """Alle varianten op (elk met een eigen cap en die op nul)? Geen varianten: False.

    Een variant zonder cap-info is onbeperkt en dus nooit uitverkocht.
    """
    infos = [avail_map.get(pk) for pk in variant_ids]
    return bool(infos) and all(info is not None and info.is_sold_out for info in infos)


def _resolved(context: Mapping[str, Any], group: str, pk: int, field: str) -> Any:
    """Vertaalde tekst uit de vooraf berekende `texts` (COMMIT_42), of None zonder context."""
    texts = context.get("texts")
    return getattr(texts, group).get((pk, field)) if texts is not None else None


class ProductCategorySerializer(serializers.ModelSerializer):  # type: ignore[misc]
    name = serializers.SerializerMethodField()

    def get_name(self, obj: ProductCategory) -> str:
        resolved = _resolved(self.context, "categories", obj.pk, "name")
        return str(resolved.text) if resolved is not None else obj.name

    class Meta:
        model = ProductCategory
        fields = ["id", "name", "slug", "display_order"]


class PickupLocationSerializer(serializers.ModelSerializer):  # type: ignore[misc]
    opening_hours = serializers.SerializerMethodField()
    image_url = serializers.SerializerMethodField()

    class Meta:
        model = PickupLocation
        fields = [
            "id",
            "name",
            "type",
            "address",
            "open_days",
            "open_day_labels",
            "opening_schedule",
            "phone",
            "opening_hours",
            "excluded_payment_methods",
            "image_url",
            "available_from",
            "available_until",
            "is_temporary",
        ]

    def get_opening_hours(self, obj: PickupLocation) -> str:
        """Return formatted opening hours (schedule-based with free-text fallback).

        De vrije tekst komt vertaald uit de context (COMMIT_44); het rooster niet.
        """
        resolved = (self.context.get("opening_hours") or {}).get((obj.pk, "opening_hours"))
        if obj.opening_schedule or resolved is None:
            return obj.formatted_opening_hours
        return str(resolved.text)

    def get_image_url(self, obj: PickupLocation) -> str:
        """Return location image URL (uploaded > Google Maps > empty)."""
        return obj.get_image_url()


class ProductSerializer(serializers.ModelSerializer):  # type: ignore[misc]
    price = serializers.SerializerMethodField()
    display_incl_vat = serializers.SerializerMethodField()
    is_new = serializers.BooleanField(read_only=True)
    image = serializers.SerializerMethodField()
    image_secondary = serializers.SerializerMethodField()
    # Kleine versies (360 px) voor tegels/mandje/zoeken; terugval op de volle foto.
    image_small = serializers.SerializerMethodField()
    image_secondary_small = serializers.SerializerMethodField()
    categories = ProductCategorySerializer(many=True, read_only=True)
    allergen_labels = serializers.SerializerMethodField()
    price_per_kg = serializers.SerializerMethodField()
    variants = serializers.SerializerMethodField()
    options = serializers.SerializerMethodField()
    vat_slug = serializers.SerializerMethodField()
    is_available = serializers.SerializerMethodField()
    availability = serializers.SerializerMethodField()
    available_days = serializers.ListField(read_only=True)
    # Eerste besteldag (bv. kerststol vanaf 1 dec): een link naar een product dat nu nog
    # niet kan, opent eerst de dagkiezer (voordeur.js).
    available_from = serializers.DateField(read_only=True)
    is_boeking = serializers.BooleanField(read_only=True)
    # Recept per mail (docs/features/digitale-download.md); de pdf zelf gaat nooit mee.
    is_digitaal = serializers.BooleanField(read_only=True)
    # Leesbaar label van de landbouwherkomst, uit Product.BIO_LANDBOUW_CHOICES (één bron).
    bio_landbouw_label = serializers.CharField(source="get_bio_landbouw_display", read_only=True)
    energy_kcal = serializers.SerializerMethodField()
    voeding_uit_recept = serializers.SerializerMethodField()
    nutritional_values_per_piece = serializers.SerializerMethodField()
    effective_custom_text_max_chars = serializers.SerializerMethodField()
    # Naam blijft het modelveld: een eigennaam wordt nooit vertaald (COMMIT_42C002).
    short_description = serializers.SerializerMethodField()
    description = serializers.SerializerMethodField()
    # Werkelijke taal en vertaalversie per getoonde tekst (docs/features/meertaligheid.md).
    text_languages = serializers.SerializerMethodField()
    # Naam met zachte afbreekpunten, alleen voor de kaart (products/services/naam_afbreken.py).
    naam_afbreek = serializers.SerializerMethodField()
    category_orders = serializers.SerializerMethodField()
    # Link naar de eigen winkelpagina (ADR-0016), leeg zonder; geen extra query.
    winkel_url = serializers.SerializerMethodField()
    # Custom_text_fee: storage is 6-decimal excl (ADR-0006), display 2-decimal.
    # Read-only voor publieke shop. Per klant: bij 100% korting nul (gratis is gratis,
    # `pricing.services.tekst_toeslag`), zodat het mandje gelijk rekent met de order.
    custom_text_fee = serializers.SerializerMethodField()

    class Meta:
        model = Product
        fields = [
            "id",
            "name",
            "naam_afbreek",
            "short_description",
            "description",
            "text_languages",
            "sku",
            "price",
            "display_incl_vat",
            "is_new",
            "image",
            "image_secondary",
            "image_small",
            "image_secondary_small",
            "badge_type",
            "rating_score",
            "rating_count",
            "categories",
            "category_orders",
            "webshop_order",
            # New detail fields
            "ingredients_text",
            "allergens",
            "allergen_labels",
            "weight_grams",
            "weight_display",
            "tags",
            # Bio-vermelding (EU-biologo, herkomst): docs/features/winkelweergave.md.
            "biologisch",
            "bio_landbouw",
            "bio_landbouw_label",
            # Tip van de bakker (docs/features/winkelweergave.md): modelvelden, geen query.
            "tip",
            "herkomst",
            "meer_info_url",
            "winkel_url",
            "price_per_kg",
            "variants",
            "options",
            "vat_slug",
            "is_available",
            "availability",
            "available_days",
            "available_from",
            # Nutrition (per 100g snapshot from recipe calculation)
            "energy_kj",
            "fat",
            "saturated_fat",
            "carbohydrates",
            "sugars",
            "protein",
            "salt",
            "energy_kcal",
            "voeding_uit_recept",
            "nutritional_values_per_piece",
            "allows_custom_text",
            "custom_text_fee",
            "effective_custom_text_max_chars",
            "is_boeking",
            "is_digitaal",
        ]

    def _get_category_price(self, obj: Product) -> Decimal | None:
        """Get price for the resolved price category (from context), fallback to retail.

        Past de persoonlijke klantkorting toe als er een account in de context
        zit (None = geen korting). Korting op excl; de incl-conversie gebeurt in
        de aanroepende methodes.
        """
        from pricing.services import resolve_price_for_account

        slug = self.context.get("price_category_slug", "retail")
        cat = PriceCategory.objects.filter(tenant=obj.tenant, slug=slug).first()
        if cat is None:
            return None
        return resolve_price_for_account(obj, cat, self.context.get("account"))

    def get_custom_text_fee(self, obj: Product) -> str | None:
        """Tekst-toeslag per stuk (excl, 2 decimalen) voor deze klant, of None zonder."""
        from pricing.services import tekst_toeslag

        if obj.custom_text_fee is None:
            return None
        return f"{tekst_toeslag(obj, self.context.get('account')):.2f}"

    def get_price(self, obj: Product) -> str | None:
        """Get display price for the resolved category (incl BTW when applicable)."""
        if obj.is_digitaal:
            return "0.00"  # een recept per mail is altijd gratis (zie order_line_pricing)
        price = self._get_category_price(obj)
        if price is None:
            return None
        if self.context.get("display_incl_vat", True) and obj.vat_category:
            price = price_excl_to_incl(price, obj.vat_category.rate)
        return str(quantize_for_display(price))

    def get_display_incl_vat(self, obj: Product) -> bool:
        """Return whether prices include VAT for the resolved category."""
        return bool(self.context.get("display_incl_vat", True))

    def get_image(self, obj: Product) -> str | None:
        """Get absolute image URL or None."""
        if obj.image:
            request = self.context.get("request")
            if request:
                return str(request.build_absolute_uri(obj.image.url))
        return None

    def get_image_secondary(self, obj: Product) -> str | None:
        """Get absolute secondary image URL or None."""
        if obj.image_secondary:
            request = self.context.get("request")
            if request:
                return str(request.build_absolute_uri(obj.image_secondary.url))
        return None

    def _absolute(self, url: str | None) -> str | None:
        """Maak een media-url absoluut; None zonder url of request."""
        request = self.context.get("request")
        if url and request:
            return str(request.build_absolute_uri(url))
        return None

    def get_image_small(self, obj: Product) -> str | None:
        """Absolute url van de kleine foto (terugval: volle foto) of None."""
        return self._absolute(obj.image_small_url)

    def get_image_secondary_small(self, obj: Product) -> str | None:
        """Absolute url van de kleine tweede foto (terugval: volle foto) of None."""
        return self._absolute(obj.image_secondary_small_url)

    def _text(self, obj: Product, field: str) -> tuple[str, str, int | None]:
        """(tekst, taal, versie) voor één veld: vertaald, of NL zonder vooraf berekende teksten."""
        resolved = _resolved(self.context, "products", obj.pk, field)
        if resolved is None:
            return str(getattr(obj, field) or ""), "nl", None
        return resolved.text, resolved.language, resolved.translation_version

    def _shown(self, obj: Product) -> dict[str, tuple[str, str, int | None]]:
        """Uitleg zoals getoond, met dezelfde terugvalregels als het model."""
        from products.utils import truncate_chars_word_boundary

        short = self._text(obj, "short_description")
        long = self._text(obj, "description")
        # Leeg kort -> ingekorte lange uitleg; leeg lang -> korte (Product.effective_*).
        if not short[0]:
            short = (truncate_chars_word_boundary(long[0], 160), long[1], long[2])
        if not long[0]:
            long = short
        return {"short_description": short, "description": long}

    def get_naam_afbreek(self, obj: Product) -> str:
        return naam_met_afbreekpunten(obj.name)

    def get_winkel_url(self, obj: Product) -> str:
        """De winkelpagina als de bakkerij die heeft en dit product er een heeft, anders leeg.

        Absoluut op het domein waar de pagina staat (``canonieke_basis_voor_tenant``): met de
        pagina's op het hoofddomein mag de link niet via een 301 van het bestel-domein lopen,
        want een browser onthoudt die en dat geeft na de omschakeling een lus (ADR-0016).
        """
        # Alleen waar de pagina echt bestaat (de view geeft de id's mee, één query); zonder die
        # context (ander gebruik van de serializer) geen link.
        if obj.pk not in self.context.get("winkelpagina_ids", frozenset()) or not obj.slug:
            return ""
        # Expliciet de webshop-urlconf: dezelfde view draait ook op de backoffice-host.
        pad = reverse("shop-winkel-product", args=[obj.slug], urlconf="shop.urls")
        return f"{canonieke_basis_voor_tenant(obj.tenant)}{pad}"

    def get_short_description(self, obj: Product) -> str:
        """Fallback-doorgang: leeg short -> getrunceerde long via Product.effective_short_description."""
        return self._shown(obj)["short_description"][0]

    def get_description(self, obj: Product) -> str:
        """Fallback-doorgang: leeg long -> short via Product.effective_long_description."""
        return self._shown(obj)["description"][0]

    def get_text_languages(self, obj: Product) -> dict[str, dict[str, Any]]:
        return {
            field: {"language": language, "version": version}
            for field, (_, language, version) in self._shown(obj).items()
        }

    def get_allergen_labels(self, obj: Product) -> list[str]:
        """Allergeencodes als namen in de taal van de bezoeker (Nederlands zonder vertaling)."""
        return allergeen_labels(obj.allergens)

    def get_price_per_kg(self, obj: Product) -> str | None:
        """
        Calculate display price per kg server-side (incl BTW when applicable).

        Returns formatted string or None if weight unknown.
        """
        if not obj.weight_grams:
            return None
        price = self._get_category_price(obj)
        if price is None:
            return None
        if self.context.get("display_incl_vat", True) and obj.vat_category:
            price = price_excl_to_incl(price, obj.vat_category.rate)
        price_per_kg = price / (Decimal(obj.weight_grams) / 1000)
        return str(round(price_per_kg, 2))

    def get_variants(self, obj: Product) -> list[dict[str, Any]]:
        """Return active variants with prices for the resolved category."""
        if obj.parent_id:
            return []
        children = self._actieve_varianten(obj)
        ctx = {**self.context, "parent_vat_category": obj.vat_category}
        data = WebshopVariantSerializer(children, many=True, context=ctx).data
        # Geen prijs = niet te koop in deze categorie (bv. een uitgezette zak): geen knop.
        return [v for v in data if v["price"] is not None]

    @staticmethod
    def _actieve_varianten(obj: Product) -> list[Product]:
        """Actieve varianten uit de prefetch (geen query per product).

        De parent wordt teruggezet op elke variant, zodat de kalender- en
        levertijd-fallback naar de parent geen query per variant kost.
        """
        # Volgorde: de ingestelde volgorde, dan aanmaakvolgorde. Op naam sorteren
        # (de modeldefault) gaf bij varianten met dezelfde naam (koffie) een
        # willekeurige volgorde, en dan stond "Cafetiere 1 kg" voor "Bonen 250 g".
        varianten = sorted(
            (v for v in obj.variants.all() if v.is_active and not v.is_archived),
            key=lambda v: (v.display_order, v.pk),
        )
        for variant in varianten:
            variant.parent = obj
        return varianten

    def get_vat_slug(self, obj: Product) -> str:
        """Return the VAT category slug for this product.

        Used by the checkout frontend to apply the correct VAT rate per cart item.
        Defaults to 'laag' (9%) when no VAT category is set - this matches
        the standard for food products in NL.
        """
        if obj.vat_category:
            return obj.vat_category.slug
        return "laag"

    def get_options(self, obj: Product) -> list[dict[str, Any]]:
        """Return de actieve keuzes van het product voor de klant-prijscategorie.

        Uit de centrale bron (``keuzes_voor``, ADR-0025): de lijstweergave rekent ze eenmalig
        voor alle producten uit (context ``keuzes``), anders één aanroep voor dit product.
        Keuzes die voor de categorie onbeschikbaar zijn, ontbreken. De btw komt van dit
        product (``optie_vat``): een keuze in een gedeelde lijst heeft zelf geen product.
        """
        from products.services.keuzes import keuzes_voor

        per_product = self.context.get("keuzes")
        if per_product is None or obj.pk not in per_product:
            per_product = keuzes_voor([obj], self.context.get("price_category"))
        opties = [k.optie for lijst in per_product[obj.pk] for k in lijst.keuzes]
        context = {**self.context, "optie_vat": obj.vat_category}
        return list(WebshopOptionSerializer(opties, many=True, context=context).data)

    def get_is_available(self, obj: Product) -> bool:
        """Return availability for the date in context, or True if no date.

        Combineert de kalender-dag-check (`is_available_on`) met de product-
        besteltijd-floor (keuze B), via ``levertijd_haalbaar`` (gedeeld met de
        varianten). Een boeking is altijd beschikbaar: de klant kiest de dag bij
        het afrekenen, en de server toetst dag en capaciteit bij het plaatsen.
        """
        return levertijd_haalbaar(obj, self.context)

    def get_category_orders(self, obj: Product) -> dict[str, int]:
        """Per-categorie webshop-volgorde uit context, ``{str(cat_id): order}``.

        Gevuld uit de eenmalig gematerialiseerde ``category_orders_map`` (geen
        N+1). Een product zonder ``ProductCategoryOrder``-rijen krijgt een leeg
        dict; de frontend valt dan terug op ``webshop_order``.
        """
        orders_map: dict[int, dict[str, int]] = self.context.get("category_orders_map", {})
        return orders_map.get(obj.pk, {})

    def get_availability(self, obj: Product) -> dict[str, Any] | None:
        """Return capacity availability info from context, or None.

        Een boeking krijgt geen cap-info ("Uitverkocht", "nog 1"): welke dagen vol
        zijn toont de afrekenkalender (``volle_boekingsdagen``).
        """
        if obj.boeking_effectief:
            return None
        avail_map: dict[int, Any] = self.context.get("availability_map", {})
        info = avail_map.get(obj.capacity_root.pk)
        # Voorraad is per variant (sinds 28 sep 2026): het hoofdproduct is pas
        # uitverkocht als alle varianten op zijn.
        if avail_map and familie_uitverkocht(
            (v.pk for v in self._actieve_varianten(obj)), avail_map
        ):
            return {"available": 0, "capacity": 0, "low_stock": False, "sold_out": True}
        if info is None:
            return None
        payload = availability_payload(info)
        if info.pool_id is not None:
            # De bak waar dit product uit komt. De winkel rekent hiermee uit wat
            # er nog over is zodra de klant andere producten uit dezelfde bak in
            # zijn mandje legt; zonder deze drie getallen zou zijn eigen mandje
            # de teller van het buurproduct niet verlagen.
            payload["pool"] = {
                "id": info.pool_id,
                "grams_per_piece": str(info.pool_grams_per_piece),
                "free_grams": str(info.pool_free_grams),
            }
        return payload

    def get_voeding_uit_recept(self, obj: Product) -> bool:
        """Waar als de voedingswaarden uit de receptberekening komen (NEVO-bronvermelding).

        Een kopie zonder recept houdt de voeding en het sync-moment; de bron blijft dezelfde.
        Ontkoppelen in het formulier maakt het sync-moment leeg.
        """
        return bool(obj.energy_kj is not None and obj.recipe_synced_at)

    def get_energy_kcal(self, obj: Product) -> float | None:
        if obj.energy_kj is None:
            return None
        return float(
            (obj.energy_kj / Decimal("4.184")).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
        )

    def get_nutritional_values_per_piece(self, obj: Product) -> dict[str, float | None] | None:
        # Per-stuk is een runtime afgeleide van per-100g snapshot + weight_grams.
        # Deze kunnen uit sync lopen als weight_grams apart gewijzigd wordt.
        if obj.energy_kj is None or not obj.weight_grams:
            return None
        factor = Decimal(obj.weight_grams) / Decimal("100")
        kcal = (obj.energy_kj / Decimal("4.184")).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
        return {
            "energy_kj": float(
                (obj.energy_kj * factor).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
            ),
            "energy_kcal": float((kcal * factor).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)),
            "fat": (
                float((obj.fat * factor).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))
                if obj.fat is not None
                else None
            ),
            "saturated_fat": (
                float(
                    (obj.saturated_fat * factor).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                )
                if obj.saturated_fat is not None
                else None
            ),
            "carbohydrates": (
                float((obj.carbohydrates * factor).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))
                if obj.carbohydrates is not None
                else None
            ),
            "sugars": (
                float((obj.sugars * factor).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))
                if obj.sugars is not None
                else None
            ),
            "protein": (
                float((obj.protein * factor).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))
                if obj.protein is not None
                else None
            ),
            "salt": (
                float((obj.salt * factor).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
                if obj.salt is not None
                else None
            ),
        }

    def get_effective_custom_text_max_chars(self, obj: Product) -> int:
        """Effective max-chars voor de tekst-op-product textarea.

        Per-product override (``custom_text_max_chars``) wint, anders
        tenant-default. Geen extra query: queryset is geladen met
        ``select_related('tenant')`` in webshop_catalog view.
        """
        return obj.effective_custom_text_max_chars()


class WebshopVariantSerializer(serializers.ModelSerializer[Product]):  # type: ignore[misc]
    """Compact variant for webshop product detail.

    Per variant: ``availability`` (eigen voorraad plus de gedeelde root-lagen),
    ``is_available`` (kalender plus eigen levertijd) en ``on_order`` (eigen
    levertijd, geen voorraad: de bakkerij bestelt ter order bij de leverancier).
    """

    price = serializers.SerializerMethodField()
    availability = serializers.SerializerMethodField()
    is_available = serializers.SerializerMethodField()
    on_order = serializers.SerializerMethodField()
    levertijd_dagen = serializers.IntegerField(
        source="min_order_cutoff_days", read_only=True, allow_null=True
    )

    class Meta:
        model = Product
        fields = [
            "id",
            "variant_name",
            "sku",
            "price",
            "weight_display",
            # Kiloprijs op de kaart van de winkelweergave (docs/features/winkelweergave.md).
            "weight_grams",
            "availability",
            "is_available",
            "on_order",
            "levertijd_dagen",
        ]

    def get_availability(self, obj: Product) -> dict[str, Any] | None:
        info = self.context.get("availability_map", {}).get(obj.pk)
        return None if info is None else availability_payload(info)

    def get_is_available(self, obj: Product) -> bool:
        return levertijd_haalbaar(obj, self.context)

    def get_on_order(self, obj: Product) -> bool:
        return obj.min_order_cutoff_days is not None and not obj.houd_voorraad

    def get_price(self, obj: Product) -> str | None:
        from pricing.services import resolve_price_for_account

        cat = self.context.get("price_category")
        if cat is None:
            slug = self.context.get("price_category_slug", "retail")
            cat = PriceCategory.objects.filter(tenant=obj.tenant, slug=slug).first()
        if cat is None:
            return None
        price = resolve_price_for_account(obj, cat, self.context.get("account"))
        if price is None:
            return None
        if self.context.get("display_incl_vat", True):
            vat_cat = obj.vat_category or self.context.get("parent_vat_category")
            if vat_cat:
                price = price_excl_to_incl(price, vat_cat.rate)
        return str(quantize_for_display(price))


class WebshopOptionSerializer(serializers.ModelSerializer[ProductOption]):  # type: ignore[misc]
    """Option for webshop product detail."""

    name = serializers.SerializerMethodField()
    price_adjustment = serializers.SerializerMethodField()
    # Getoonde taal en vertaalversie; het mandje stuurt ze terug als bewijs (COMMIT_49C001).
    text_language = serializers.SerializerMethodField()
    text_version = serializers.SerializerMethodField()

    class Meta:
        model = ProductOption
        fields = ["id", "name", "price_adjustment", "text_language", "text_version"]

    def get_name(self, obj: ProductOption) -> str:
        resolved = _resolved(self.context, "options", obj.pk, "name")
        return str(resolved.text) if resolved is not None else obj.name

    def get_text_language(self, obj: ProductOption) -> str:
        resolved = _resolved(self.context, "options", obj.pk, "name")
        return str(resolved.language) if resolved is not None else "nl"

    def get_text_version(self, obj: ProductOption) -> int | None:
        resolved = _resolved(self.context, "options", obj.pk, "name")
        if resolved is None or resolved.language == "nl":
            return None
        return int(resolved.translation_version) if resolved.translation_version else None

    def get_price_adjustment(self, obj: ProductOption) -> str:
        """Return de meerprijs voor de klant-prijscategorie, incl BTW waar van toepassing.

        Bedrag per categorie via `resolve_option_adjustment` (B1-terugval bij geen
        rij). Daarna de optie-korting als de klant `discount_includes_options` aan
        heeft (op excl), dan de incl-conversie via `price_excl_to_incl`. Zonder
        categorie-context valt het terug op het flat `price_adjustment`.
        """
        from pricing.services import apply_account_discount, resolve_option_adjustment

        price_category = self.context.get("price_category")
        if price_category is not None:
            adjustment = resolve_option_adjustment(obj, price_category)
            if adjustment is None:
                # Onbeschikbaar voor deze categorie (get_options filtert dit al weg);
                # fail-closed: toon 0 i.p.v. een misleidend bedrag.
                adjustment = Decimal("0")
        else:
            adjustment = obj.price_adjustment

        from pricing.services import optiekorting_geldt

        account = self.context.get("account")
        # Bij 100% korting telt het optie-vinkje als aan (gratis is gratis).
        if optiekorting_geldt(account):
            discounted = apply_account_discount(adjustment, account)
            if discounted is not None:
                adjustment = discounted

        if "optie_vat" in self.context:
            vat = self.context["optie_vat"]
        else:
            vat = obj.product.vat_category if obj.product else None
        if self.context.get("display_incl_vat", True) and vat:
            return str(price_excl_to_incl(adjustment, vat.rate))
        return str(quantize_for_display(adjustment))

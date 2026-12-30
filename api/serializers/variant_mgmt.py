"""Serializers voor variant-management in de backoffice.

Geextraheerd uit ``product_mgmt.py`` (ADR-0001: dat bestand kruist 400 bij
uitbreiding). Een variant IS een ``Product`` met self-FK ``parent``; er is
geen apart variant-model en geen nieuwe prijskolom. Schrijven gebeurt via
``ProductManagementSerializer`` (parent/weight/display_order) plus de
prijs-payload (``set_product_price`` -> cascade uit COMMIT_2).

``VariantSummarySerializer`` is read-only en wordt genest onder
``ProductManagementSerializer.variants``. De per-variant prijs-lookups lezen
de tenant-default-categorie uit de serializer-context (gezet door de viewset)
en de geprefetchte ``prices`` om N+1 te voorkomen; bij directe instantiatie
zonder context valt het terug op een query.
"""

from __future__ import annotations

from decimal import Decimal

from rest_framework import serializers

from pricing.utils import price_excl_to_incl, quantize_for_display
from products.models import PriceCategory, Product


class VariantSummarySerializer(serializers.ModelSerializer[Product]):  # type: ignore[misc]
    """Compact variant info for parent product listing (read-only)."""

    default_price = serializers.SerializerMethodField()
    default_price_incl = serializers.SerializerMethodField()
    display_incl_vat = serializers.SerializerMethodField()

    class Meta:
        model = Product
        fields = [
            "id",
            "variant_name",
            "sku",
            "weight_grams",
            "weight_display",
            "display_order",
            "default_price",
            "default_price_incl",
            "display_incl_vat",
        ]

    def _get_default_category(self, obj: Product) -> PriceCategory | None:
        """Default price category voor de tenant, uit context of (fallback) query."""
        cached: PriceCategory | None = self.context.get("default_category")
        if cached is not None:
            return cached
        return PriceCategory.objects.filter(tenant=obj.tenant, is_default=True).first()

    def _get_own_default_price(self, obj: Product) -> Decimal | None:
        """Variant-eigen default-categorie-prijs uit de geprefetchte prices.

        Geen parent-fallback (gedrag van Product.get_default_price): een variant
        zonder eigen default-prijs toont niets. Leest obj.prices.all() (prefetch)
        i.p.v. .filter() zodat er geen query per variant ontstaat.
        """
        default_cat = self._get_default_category(obj)
        if default_cat is None:
            return None
        for pp in obj.prices.all():
            if pp.category_id == default_cat.pk:
                return pp.price
        return None

    def get_default_price(self, obj: Product) -> str | None:
        """Default-category price excl BTW (quantize naar display)."""
        price = self._get_own_default_price(obj)
        return str(quantize_for_display(price)) if price is not None else None

    def get_default_price_incl(self, obj: Product) -> str | None:
        """Default-category price incl BTW."""
        price = self._get_own_default_price(obj)
        if price is None:
            return None
        vat_rate = obj.vat_category.rate if obj.vat_category else Decimal("0")
        return str(price_excl_to_incl(price, vat_rate))

    def get_display_incl_vat(self, obj: Product) -> bool:
        """Whether the default category displays prices incl VAT."""
        cat = self._get_default_category(obj)
        return cat.display_incl_vat if cat else True


__all__ = ["VariantSummarySerializer"]

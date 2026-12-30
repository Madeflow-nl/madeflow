"""Serializers voor de backoffice optieprijzen-per-prijscategorie matrix.

Apart van `product_mgmt.py` (onder de 400-regelgrens). Read levert per actieve
categorie een rij met excl/incl + beschikbaarheid + B1-terugval-markering;
write slaat `ProductOptionPrice`-rijen op (excl is de bron, ADR-0006). incl wordt
nooit gepersisteerd: afgeleid via `price_excl_to_incl`.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from rest_framework import serializers

from pricing.utils import price_excl_to_incl, quantize_for_display
from products.models import PriceCategory, ProductOption, ProductOptionPrice


class OptionCategoryPriceMatrixSerializer(serializers.Serializer):  # type: ignore[misc]
    """Read-only matrix: per actieve categorie het optie-bedrag (excl + incl).

    Geen `ProductOptionPrice`-rij voor een categorie -> B1-terugval op
    `option.price_adjustment`, met `is_derived=True` zodat de UI de terugval kan
    markeren. Verwacht `active_categories` in de context (lijst PriceCategory) om
    N+1 te vermijden; valt terug op een query als die ontbreekt.
    """

    option_id = serializers.IntegerField(source="id", read_only=True)
    name = serializers.CharField(read_only=True)
    categories = serializers.SerializerMethodField()

    def _active_categories(self, option: ProductOption) -> list[PriceCategory]:
        cats = self.context.get("active_categories")
        if cats is not None:
            return list(cats)
        return list(
            PriceCategory.objects.for_tenant(option.lijst.tenant)
            .filter(is_active=True)
            .order_by("display_order")
        )

    def get_categories(self, option: ProductOption) -> list[dict[str, Any]]:
        product = option.product
        vat_rate = product.vat_category.rate if product and product.vat_category else Decimal("0")
        row_by_cat: dict[int, ProductOptionPrice] = {
            r.category_id: r for r in option.category_prices.all()
        }
        result: list[dict[str, Any]] = []
        for cat in self._active_categories(option):
            row = row_by_cat.get(cat.pk)
            if row is not None:
                excl = row.price_adjustment
                is_available = row.is_available
                is_derived = False
            else:
                excl = option.price_adjustment
                is_available = True
                is_derived = True
            excl_display = quantize_for_display(excl)
            result.append(
                {
                    "category": cat.pk,
                    "category_name": cat.name,
                    "category_slug": cat.slug,
                    "display_incl_vat": cat.display_incl_vat,
                    "price_excl": str(excl_display),
                    "price_incl": str(price_excl_to_incl(excl, vat_rate)),
                    "is_available": is_available,
                    "is_derived": is_derived,
                }
            )
        return result


class OptionCategoryPriceRowSerializer(serializers.Serializer):  # type: ignore[misc]
    """Eén schrijf-rij: bedrag + beschikbaarheid voor een prijscategorie."""

    category = serializers.IntegerField()
    price_excl = serializers.DecimalField(max_digits=12, decimal_places=2)
    is_available = serializers.BooleanField(default=True)

    def validate_category(self, value: int) -> PriceCategory:
        """Categorie moet bij de tenant van de request horen en actief zijn."""
        request = self.context.get("request")
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            raise serializers.ValidationError("Geen bakkerij gevonden.")
        cat: PriceCategory | None = PriceCategory.objects.filter(
            pk=value, tenant=tenant, is_active=True
        ).first()
        if cat is None:
            raise serializers.ValidationError("Onbekende of niet-toegestane prijscategorie.")
        return cat


class OptionCategoryPriceWriteSerializer(serializers.Serializer):  # type: ignore[misc]
    """Schrijft de optie-prijzen-matrix weg als `ProductOptionPrice`-rijen.

    excl is de opgeslagen bron; incl wordt nooit gepersisteerd. `save()` doet
    `update_or_create` per (option, category), zodat herhaald opslaan idempotent
    is en bestaande rijen bijwerkt i.p.v. dupliceert.
    """

    rows = OptionCategoryPriceRowSerializer(many=True)

    def save(self, **kwargs: Any) -> ProductOption:
        option: ProductOption = self.context["option"]
        for row in self.validated_data["rows"]:
            ProductOptionPrice.objects.update_or_create(
                option=option,
                category=row["category"],
                defaults={
                    "price_adjustment": row["price_excl"],
                    "is_available": row["is_available"],
                },
            )
        return option

"""Serializers voor keuzelijsten, keuzes en koppelingen (ADR-0025).

Alleen vorm: verplichte velden, getallen en lengtes. De regels (zaak, gekoppelde lijst niet
verwijderen, min/max) staan in ``products/services/keuzes_beheer.py``.
"""

from __future__ import annotations

from decimal import Decimal

from rest_framework import serializers

from products.models import Keuzelijst, ProductKeuzelijst, ProductOption


class KeuzeSerializer(serializers.ModelSerializer[ProductOption]):  # type: ignore[misc]
    # Opslag 6 decimalen excl. btw (ADR-0006), weergave 2.
    price_adjustment = serializers.DecimalField(
        max_digits=12, decimal_places=2, required=False, default=Decimal("0.00")
    )
    getal = serializers.IntegerField(min_value=0, max_value=9999, required=False, allow_null=True)
    # Stip in de kassa (PLAN_KASSA_ZOALS_DE_DEMO): #RRGGBB of leeg, zelfde regel als het model.
    kleur = serializers.RegexField(
        r"^(#[0-9A-Fa-f]{6})?$", max_length=7, required=False, allow_blank=True
    )

    class Meta:
        model = ProductOption
        fields = ["id", "name", "price_adjustment", "getal", "kleur", "is_active", "display_order"]


class KeuzelijstSerializer(serializers.ModelSerializer[Keuzelijst]):  # type: ignore[misc]
    naam = serializers.CharField(max_length=100)
    keuzes = KeuzeSerializer(many=True, read_only=True)
    producten = serializers.SerializerMethodField()
    # De eigen lijst "Opties" van één product (keuzes met een product): die beheer je in de
    # optiekaart van dat product, niet als gedeelde lijst.
    eigen_product = serializers.SerializerMethodField()

    class Meta:
        model = Keuzelijst
        fields = ["id", "naam", "volgorde", "keuzes", "producten", "eigen_product"]

    def get_producten(self, obj: Keuzelijst) -> list[str]:
        return [k.product.name for k in obj.koppelingen.all()]

    def get_eigen_product(self, obj: Keuzelijst) -> int | None:
        return next((k.product_id for k in obj.keuzes.all() if k.product_id), None)


class KoppelingSerializer(serializers.ModelSerializer[ProductKeuzelijst]):  # type: ignore[misc]
    lijst = serializers.IntegerField(source="lijst_id", min_value=1)
    lijst_naam = serializers.CharField(source="lijst.naam", read_only=True)
    eigen = serializers.SerializerMethodField()
    min = serializers.IntegerField(min_value=0, max_value=99, required=False, default=0)
    max = serializers.IntegerField(min_value=1, max_value=99, required=False, default=1)

    class Meta:
        model = ProductKeuzelijst
        fields = [
            "id",
            "lijst",
            "lijst_naam",
            "eigen",
            "min",
            "max",
            "herhaling_mag",
            "volgorde",
            "op_klantbon",
            "niet_aan_balie",
        ]

    def get_eigen(self, obj: ProductKeuzelijst) -> bool:
        """De eigen lijst "Opties" van dit product (staat al in de optiekaart)."""
        return obj.lijst.keuzes.filter(product_id=obj.product_id).exists()

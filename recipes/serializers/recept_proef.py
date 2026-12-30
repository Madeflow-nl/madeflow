"""Serializers voor proeven van een recept (ADR-0023, PLAN_RECEPT_VERSIES COMMIT_B4)."""

from __future__ import annotations

from rest_framework import serializers

from recipes.serializers.recipe_crud import (
    RecipeProductionUpdateSerializer,
    RecipeStructureUpdateSerializer,
)


class ProefStructuurSerializer(RecipeStructureUpdateSerializer):
    """Zelfde invoer als de structuur-opslag, zonder de stale-write-guard van het live recept.

    Een proef raakt het live recept niet; de guard zit op de proef zelf (``geladen_bijgewerkt``).
    """

    loaded_updated_at = None


class ProefMakenSerializer(serializers.Serializer):  # type: ignore[misc]
    """Nieuwe proef: een naam en optioneel de versie waarop hij voortbouwt."""

    naam = serializers.CharField(max_length=80)
    basis_id = serializers.IntegerField(required=False, allow_null=True, min_value=1)


class ProefProductSerializer(serializers.Serializer):  # type: ignore[misc]
    """Eén product in een proef: stuks per batch (leeg = het aantal van het recept) of gewicht.

    Alleen de getypte velden; een ontbrekend veld blijft zoals het in de proef staat.
    """

    product_id = serializers.IntegerField(min_value=1)
    stuks_per_batch = serializers.IntegerField(
        min_value=1, max_value=100000, allow_null=True, required=False
    )
    weight_grams = serializers.IntegerField(min_value=1, max_value=100000, required=False)
    # De keuze als de batch een ander gewicht per stuk geeft dan het product (``kies_gewicht``).
    gewicht_keuze = serializers.ChoiceField(choices=["batch", "stuk"], required=False)


class ProefOpslaanSerializer(serializers.Serializer):  # type: ignore[misc]
    """Een stand van de proef: structuur en (optioneel) productievelden en producten."""

    structuur = ProefStructuurSerializer()
    productie = RecipeProductionUpdateSerializer(required=False)
    producten = ProefProductSerializer(many=True, required=False)
    geladen_bijgewerkt = serializers.DateTimeField()
    # Per gewijzigd gedeeld subrecept (id als tekst): "alle" recepten of "eigen" kopie (B7).
    subrecept_keuzes = serializers.DictField(
        child=serializers.ChoiceField(choices=["alle", "eigen"]), required=False, default=dict
    )

    def validate_subrecept_keuzes(self, value: dict[str, str]) -> dict[int, str]:
        try:
            return {int(k): v for k, v in value.items()}
        except ValueError as exc:
            raise serializers.ValidationError("subrecept-id moet een getal zijn") from exc


class InGebruikSerializer(serializers.Serializer):  # type: ignore[misc]
    """In gebruik nemen: zonder datum of vandaag = direct, een latere dag = gepland."""

    ingangsdatum = serializers.DateField(required=False, allow_null=True)
    # De ``bijgewerkt`` uit de gevolgen die het scherm toonde; verplicht, fail-closed.
    geladen_bijgewerkt = serializers.DateTimeField()


class VersieQuerySerializer(serializers.Serializer):  # type: ignore[misc]
    """``?versie=<id>`` op de detail-API: open het recept in de stand van die versie (B8a)."""

    versie = serializers.IntegerField(required=False, min_value=1)


class ProefVoorbeeldSerializer(serializers.Serializer):  # type: ignore[misc]
    """Voorbeeld van een open proef (ADR-0027): dezelfde invoer als proef opslaan, zonder guard."""

    versie = serializers.IntegerField(min_value=1)
    structuur = ProefStructuurSerializer()
    productie = RecipeProductionUpdateSerializer(required=False, allow_null=True)
    producten = ProefProductSerializer(many=True, required=False)

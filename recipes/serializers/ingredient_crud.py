"""DRF Serializers for ingredient CRUD endpoints.

Split from the monolithic serializers.py per CLAUDE.md file-size rule.
"""

from __future__ import annotations

from django.utils.translation import gettext as _
from rest_framework import serializers

from core.constants import EU_ALLERGEN_CODES
from recipes.constants import IngredientCategory, IngredientUnit


class MarkAllergenFreeSerializer(serializers.Serializer):  # type: ignore[misc]
    """Validate POST /recipes/api/ingredients/mark-allergen-free/ payload."""

    ingredient_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1), allow_empty=False
    )


class IngredientCreateSerializer(serializers.Serializer):  # type: ignore[misc]
    """Validate POST /recipes/api/ingredients/create/ payload."""

    name = serializers.CharField(max_length=200)
    # Gekozen op de ingrediëntenpagina; leeg of "overig" laat de naam raden (service).
    category = serializers.ChoiceField(choices=IngredientCategory.CHOICES, required=False)
    allergens = serializers.ListField(child=serializers.CharField(), required=False, default=list)
    # Nieuw-ingrediënt-modal: de bakker bevestigde de allergenen, koos "bevat geen allergenen",
    # koos de soort zelf, of koos bewust geen automatische allergenen/voeding ("later").
    allergens_bevestigd = serializers.BooleanField(required=False)
    allergen_free = serializers.BooleanField(required=False, default=False)
    categorie_gekozen = serializers.BooleanField(required=False, default=False)
    auto_allergenen = serializers.BooleanField(required=False, default=True)
    auto_voeding = serializers.BooleanField(required=False, default=True)
    cost_per_kg = serializers.DecimalField(
        max_digits=8,
        decimal_places=2,
        required=False,
        allow_null=True,
    )
    energy_kj = serializers.DecimalField(
        max_digits=7,
        decimal_places=0,
        required=False,
        allow_null=True,
    )
    fat = serializers.DecimalField(
        max_digits=7,
        decimal_places=1,
        required=False,
        allow_null=True,
    )
    saturated_fat = serializers.DecimalField(
        max_digits=7,
        decimal_places=2,
        required=False,
        allow_null=True,
    )
    carbohydrates = serializers.DecimalField(
        max_digits=7,
        decimal_places=1,
        required=False,
        allow_null=True,
    )
    sugars = serializers.DecimalField(
        max_digits=7,
        decimal_places=1,
        required=False,
        allow_null=True,
    )
    protein = serializers.DecimalField(
        max_digits=7,
        decimal_places=1,
        required=False,
        allow_null=True,
    )
    salt = serializers.DecimalField(
        max_digits=7,
        decimal_places=2,
        required=False,
        allow_null=True,
    )

    def validate_name(self, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise serializers.ValidationError(_("Ingredientnaam is verplicht"))
        return stripped

    def validate_allergens(self, value: list[str]) -> list[str]:
        invalid = [c for c in value if c not in EU_ALLERGEN_CODES]
        if invalid:
            raise serializers.ValidationError(
                _("Ongeldige allergeencodes: %(codes)s") % {"codes": ", ".join(invalid)}
            )
        return value


class IngredientUpdateSerializer(serializers.Serializer):  # type: ignore[misc]
    """Validate POST /recipes/api/ingredients/<id>/update/ payload."""

    name = serializers.CharField(max_length=200, required=False)
    category = serializers.ChoiceField(choices=IngredientCategory.CHOICES, required=False)
    allergens = serializers.ListField(child=serializers.CharField(), required=False)
    cost_per_kg = serializers.DecimalField(
        max_digits=8,
        decimal_places=2,
        required=False,
        allow_null=True,
    )
    unit = serializers.ChoiceField(choices=IngredientUnit.CHOICES, required=False)
    allergen_free = serializers.BooleanField(required=False)
    allergens_bevestigd = serializers.BooleanField(required=False)
    energy_kj = serializers.DecimalField(
        max_digits=7,
        decimal_places=0,
        required=False,
        allow_null=True,
    )
    fat = serializers.DecimalField(
        max_digits=7,
        decimal_places=1,
        required=False,
        allow_null=True,
    )
    saturated_fat = serializers.DecimalField(
        max_digits=7,
        decimal_places=2,
        required=False,
        allow_null=True,
    )
    carbohydrates = serializers.DecimalField(
        max_digits=7,
        decimal_places=1,
        required=False,
        allow_null=True,
    )
    sugars = serializers.DecimalField(
        max_digits=7,
        decimal_places=1,
        required=False,
        allow_null=True,
    )
    protein = serializers.DecimalField(
        max_digits=7,
        decimal_places=1,
        required=False,
        allow_null=True,
    )
    salt = serializers.DecimalField(
        max_digits=7,
        decimal_places=2,
        required=False,
        allow_null=True,
    )

    def validate_name(self, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise serializers.ValidationError(_("Ingredientnaam is verplicht"))
        return stripped

    def validate_allergens(self, value: list[str]) -> list[str]:
        invalid = [c for c in value if c not in EU_ALLERGEN_CODES]
        if invalid:
            raise serializers.ValidationError(
                _("Ongeldige allergeencodes: %(codes)s") % {"codes": ", ".join(invalid)}
            )
        return value


class IngredientVoorstelQuerySerializer(serializers.Serializer):  # type: ignore[misc]
    """Validate GET /recipes/api/ingredients/voorstel/?name= query."""

    name = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")

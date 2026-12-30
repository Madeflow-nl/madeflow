"""DRF Serializers for recipe CRUD endpoints.

Split from the monolithic serializers.py per CLAUDE.md file-size rule.
Contains: recipe create/update, structure-update (wizard), production-update
(sheet), category-change, and the ingredient/component input nested serializers.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from django.utils.translation import gettext as _
from rest_framework import serializers
from rest_framework.settings import api_settings

from recipes.constants import (
    MELDING_GEEN_BATCHGEWICHT,
    Uitgang,
    VoorraadEenheid,
)
from recipes.services.recipe_create import MAX_NESTING_DEPTH


def _payload_components_depth(components_list: list[dict[str, Any]] | None) -> int:
    """Bereken max nesting-diepte van een raw components-payload.

    Spiegelt `_components_depth` in de service-laag maar werkt op dicts in
    plaats van ComponentInput-objecten. Single source of truth voor de
    constant blijft `MAX_NESTING_DEPTH` in recipe_create.py.
    """
    if not components_list:
        return 0
    max_below = 0
    for c in components_list:
        if not isinstance(c, dict):
            continue
        new_recipe = c.get("new_recipe")
        if isinstance(new_recipe, dict):
            sub = new_recipe.get("components")
            if sub:
                d = _payload_components_depth(sub)
                if d > max_below:
                    max_below = d
    return 1 + max_below


def _validate_components_depth(components_list: list[dict[str, Any]] | None) -> None:
    """Raise ValidationError als components-payload dieper nest dan MAX_NESTING_DEPTH."""
    if _payload_components_depth(components_list) > MAX_NESTING_DEPTH:
        raise serializers.ValidationError(
            {
                "components": _("Recept-nesting te diep (max %(max)s niveaus)")
                % {"max": MAX_NESTING_DEPTH}
            }
        )


class RecipeIngredientInputSerializer(serializers.Serializer):  # type: ignore[misc]
    """Single ingredient for recipe create/update."""

    ingredient_name = serializers.CharField(allow_blank=True, default="")
    percentage = serializers.DecimalField(
        max_digits=9,
        decimal_places=4,
        required=False,
        allow_null=True,
        default=None,
    )
    amount_grams = serializers.DecimalField(
        max_digits=10,
        decimal_places=2,
        required=False,
        allow_null=True,
        default=None,
    )
    input_mode = serializers.CharField(required=False, default="pct")
    is_flour = serializers.BooleanField(required=False, allow_null=True, default=None)
    is_weekwater = serializers.BooleanField(required=False, default=False)
    display_order = serializers.IntegerField(required=False, default=0)

    def to_internal_value(self, data: dict[str, Any]) -> dict[str, Any]:
        for f in ("percentage", "amount_grams"):
            if isinstance(data.get(f), str) and not data[f].strip():
                data = {**data, f: None}
        return super().to_internal_value(data)  # type: ignore[no-any-return]


class RecipeComponentInputSerializer(serializers.Serializer):  # type: ignore[misc]
    """Single component for recipe create/update."""

    child_recipe_id = serializers.IntegerField(required=False, allow_null=True)
    new_recipe = serializers.DictField(required=False, allow_null=True)
    role = serializers.CharField(required=False, default="voorbereiding")
    # Niet meegestuurd = None: de service houdt dan de vlag die er stond (of False bij een
    # nieuwe koppeling). Het receptscherm stuurde hem tot 4 dec 2026 nooit mee.
    is_main_dough_ingredient = serializers.BooleanField(
        required=False, allow_null=True, default=None
    )
    display_order = serializers.IntegerField(required=False, default=0)
    # Alleen het receptscherm stuurt dit, bij een net gekozen subrecept: kwam het getal van de
    # bakker? False weigert een nieuw koppel (koude blik 8 dec 2026, punt 1).
    gewicht_getypt = serializers.BooleanField(required=False, allow_null=True, default=None)
    amount_grams = serializers.DecimalField(
        max_digits=10,
        decimal_places=2,
        required=False,
        allow_null=True,
        default=None,
    )
    percentage = serializers.DecimalField(
        max_digits=9,
        decimal_places=4,
        required=False,
        allow_null=True,
        default=None,
    )

    def to_internal_value(self, data: dict[str, Any]) -> dict[str, Any]:
        for f in ("amount_grams", "percentage"):
            if isinstance(data.get(f), str) and not data[f].strip():
                data = {**data, f: None}
        return super().to_internal_value(data)  # type: ignore[no-any-return]


def _optional_decimal(value: str | None) -> Decimal | None:
    """Convert a string to Decimal or None for optional decimal fields."""
    if not value:
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        raise serializers.ValidationError(_("Ongeldige waarde")) from None


class RecipeCreateSerializer(serializers.Serializer):  # type: ignore[misc]
    """Validate POST /recipes/api/recipes/create/ payload."""

    name = serializers.CharField(max_length=200)
    production_loss = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    bake_loss = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    default_quantity = serializers.IntegerField(required=False, default=1, min_value=1)
    input_mode = serializers.CharField(required=False, default="gram")
    notes = serializers.CharField(required=False, allow_blank=True, default="", max_length=2000)
    prep_time_hours = serializers.IntegerField(required=False, allow_null=True)
    category = serializers.CharField(required=False, allow_blank=True, default="")
    category_id = serializers.IntegerField(required=False, allow_null=True)
    preparation_steps = serializers.ListField(required=False, allow_null=True)
    ingredients = RecipeIngredientInputSerializer(many=True, required=False, default=list)
    components = RecipeComponentInputSerializer(many=True, required=False, default=list)
    # "+ Subrecept > Maak aan" op het receptscherm: alleen een naam; de bakker vult het daarna.
    leeg_subrecept = serializers.BooleanField(required=False, default=False)
    # Regels die in een net aangemaakt subrecept getypt zijn (zoals opslaan ze meestuurt); zonder
    # dit bleef zo'n subrecept leeg (ne9-soaker2, onderzoek "niet eenduidig", de productowner 9 dec "1a").
    modified_child_recipes = serializers.ListField(
        child=serializers.DictField(), required=False, allow_null=True
    )
    # Per batch bij aanmaken (R12a): het stuksgewicht volgt uit de batch. False = per stuk gekozen:
    # het recept blijft per stuk (besluit productowner 8 dec, 5a). Weggelaten = het oude gedrag.
    batch_invoer = serializers.BooleanField(required=False, allow_null=True, default=None)

    def to_internal_value(self, data: Any) -> dict[str, Any]:
        """Gesloten lijst (R16e): een stuksgewicht (of ander onbekend veld) is geen invoer meer;
        de batch volgt uit de regels."""
        _weiger_onbekend(data, self)
        return super().to_internal_value(data)  # type: ignore[no-any-return]

    def validate_name(self, value: str) -> str:
        """Strip and validate recipe name."""
        stripped = value.strip()
        if not stripped:
            raise serializers.ValidationError(_("Receptnaam is verplicht"))
        return stripped

    def validate_production_loss(self, value: str | None) -> Decimal | None:
        """Convert to Decimal or None."""
        return _optional_decimal(value)

    def validate_bake_loss(self, value: str | None) -> Decimal | None:
        """Convert to Decimal or None."""
        return _optional_decimal(value)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """At least ingredients or components required + depth-cap."""
        has_ingredients = bool(attrs.get("ingredients"))
        has_components = bool(attrs.get("components"))
        if not has_ingredients and not has_components and not attrs.get("leeg_subrecept"):
            raise serializers.ValidationError(_("Voeg minstens één ingrediënt of subrecept toe."))
        _validate_components_depth(attrs.get("components"))
        return attrs


class RecipeStructureUpdateSerializer(serializers.Serializer):  # type: ignore[misc]
    """Validate POST /recipes/api/recipes/<id>/structure-update/ payload.

    Raakt ALLEEN structurele velden: naam, input_mode, notes, prep_time_hours,
    category, ingredients, components, preparation_steps. Productie-velden
    (batch, production_loss, bake_loss, default_quantity) blijven ongewijzigd.
    """

    name = serializers.CharField(max_length=200)
    input_mode = serializers.CharField(required=False, default="gram")
    notes = serializers.CharField(required=False, allow_blank=True, default="", max_length=2000)
    prep_time_hours = serializers.IntegerField(required=False, allow_null=True)
    category = serializers.CharField(required=False, allow_blank=True, default="")
    category_id = serializers.IntegerField(required=False, allow_null=True)
    ingredients = RecipeIngredientInputSerializer(many=True, required=False, default=list)
    components = RecipeComponentInputSerializer(many=True, required=False, default=list)
    preparation_steps = serializers.ListField(required=False, allow_null=True)
    modified_child_recipes = serializers.ListField(required=False, allow_null=True)
    # Stale-write-guard (buitendeur): verplicht, fail-closed. De client stuurt
    # de updated_at terug die hij bij het laden kreeg; de view weigert met 409
    # als het recept intussen gewijzigd is.
    loaded_updated_at = serializers.DateTimeField(
        required=True,
        error_messages={
            "required": "loaded_updated_at ontbreekt (stale-write-guard): herlaad de pagina",
            "invalid": "loaded_updated_at is ongeldig (stale-write-guard): herlaad de pagina",
        },
    )

    def validate_name(self, value: str) -> str:
        """Strip and validate recipe name."""
        stripped = value.strip()
        if not stripped:
            raise serializers.ValidationError(_("Receptnaam is verplicht"))
        return stripped

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """Cross-field: at least ingredients or components required + depth-cap."""
        has_ingredients = bool(attrs.get("ingredients"))
        has_components = bool(attrs.get("components"))
        if not has_ingredients and not has_components:
            raise serializers.ValidationError(_("Minimaal ingredients of components vereist"))
        _validate_components_depth(attrs.get("components"))
        return attrs


class RecipeProductionUpdateSerializer(serializers.Serializer):  # type: ignore[misc]
    """Validate POST /recipes/api/recipes/<id>/production-update/ payload.

    Raakt ALLEEN productie-velden. Structurele velden (ingredients, components,
    preparation_steps, naam, categorie, notes) blijven ongewijzigd.
    """

    default_quantity = serializers.IntegerField(required=False, min_value=1, allow_null=True)
    # Het batchgewicht in gram (R16e, G5: alles naar rato; ``ZetBatch``). Het stuksgewicht is geen
    # invoer meer: het volgt uit batch, aantal en verlies.
    batch_g = serializers.DecimalField(
        max_digits=10, decimal_places=2, min_value=Decimal("0.01"), required=False, allow_null=True
    )
    production_loss = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    bake_loss = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    # Voorraad (maak-artikel): opt-in per recept. voorraad_eenheid wordt afgeleid
    # uit uitgang, niet los ingevoerd (de bakker kiest alleen verkoop/verbruik).
    houd_voorraad = serializers.BooleanField(required=False, allow_null=True)
    uitgang = serializers.ChoiceField(choices=Uitgang.CHOICES, required=False, allow_null=True)
    batch_invoer = serializers.BooleanField(required=False, allow_null=True)
    # De kuip bestaat niet meer: leeg mag (een oud open scherm), een getal krijgt een melding.
    batch_gewicht = serializers.CharField(
        required=False, allow_null=True, allow_blank=True, write_only=True
    )

    def to_internal_value(self, data: Any) -> dict[str, Any]:
        """Gesloten lijst, ook genest (opslaan, proef): een stuksgewicht van een oud open scherm
        is 400 met "herlaad", geen stille wijziging (R16e)."""
        _weiger_onbekend(data, self)
        return super().to_internal_value(data)  # type: ignore[no-any-return]

    def validate_batch_gewicht(self, value: str | None) -> None:
        if value not in (None, ""):
            raise serializers.ValidationError(MELDING_GEEN_BATCHGEWICHT)
        return None

    def validate_production_loss(self, value: str | None) -> Decimal | None:
        return _optional_decimal(value)

    def validate_bake_loss(self, value: str | None) -> Decimal | None:
        return _optional_decimal(value)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """Cross-field: minimaal 1 veld aanwezig; eenheid afgeleid uit uitgang."""
        payload_fields = (
            "default_quantity",
            "batch_g",
            "production_loss",
            "bake_loss",
            "houd_voorraad",
            "uitgang",
            "batch_invoer",
        )
        # Een leeg meegestuurd verlies telt ook: in het ene opslagverzoek = volg standaard (R12a).
        provided = [
            f
            for f in payload_fields
            if attrs.get(f) is not None or (f in ("production_loss", "bake_loss") and f in attrs)
        ]
        attrs.pop("batch_gewicht", None)
        if not provided:
            raise serializers.ValidationError(_("Minimaal 1 veld vereist (productie of voorraad)."))
        # Invariant: verbruik telt in gram, verkoop in stuks. Server leidt de
        # eenheid af zodat Recipe.clean() nooit weigert (de bakker kiest 'm niet).
        if attrs.get("uitgang") is not None:
            attrs["voorraad_eenheid"] = (
                VoorraadEenheid.GRAM
                if attrs["uitgang"] == Uitgang.VERBRUIK
                else VoorraadEenheid.STUKS
            )
        return attrs


class RecipeCategoryChangeSerializer(serializers.Serializer):  # type: ignore[misc]
    """Validate POST /recipes/api/recipes/<id>/category/ payload."""

    category_id = serializers.IntegerField(required=False, allow_null=True)


class RecipeEenhedenSerializer(serializers.Serializer):  # type: ignore[misc]
    """Validate POST /recipes/api/recipes/<id>/eenheden/: g of kg voor het recept en per regel."""

    standaard = serializers.ChoiceField(choices=["", "g", "kg"], allow_blank=True)
    regels = serializers.DictField(
        child=serializers.ChoiceField(choices=["g", "kg"]), required=False, default=dict
    )
    # Een proef van dit recept: de keuze geldt dan alleen daar (eindproef 9 dec, de productowner "1a").
    versie = serializers.IntegerField(required=False, min_value=1)


class BasisdeegLinkSerializer(serializers.Serializer):  # type: ignore[misc]
    """Validate POST /recipes/api/recipes/<id>/link-basisdeeg/ payload.

    Buitendeur voor `link_basisdeeg`. Twee modi:
    - ``rest_gewicht`` (default): het basisdeeg neemt het rest-gewicht (pct=None);
      bedoeld voor "basis + verdringende extra" (Pain Germé + soaker).
    - ``percentage``: het basisdeeg krijgt een expliciet component-percentage.
    """

    MODE_REST = "rest_gewicht"
    MODE_PERCENTAGE = "percentage"

    source_recipe_id = serializers.IntegerField()
    mode = serializers.ChoiceField(
        choices=[MODE_REST, MODE_PERCENTAGE],
        default=MODE_REST,
    )
    # Alleen de melding vooraf (R13a, ``plan_koppelen``): niets schrijven.
    alleen_plan = serializers.BooleanField(required=False, default=False)
    percentage = serializers.DecimalField(
        max_digits=9,
        decimal_places=4,
        required=False,
        allow_null=True,
        default=None,
    )

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if attrs["mode"] == self.MODE_PERCENTAGE and attrs.get("percentage") is None:
            raise serializers.ValidationError(
                {"percentage": _("Percentage is verplicht bij percentage-modus.")}
            )
        return attrs


def _onbekend(data: Any, serializer: serializers.Serializer) -> list[str]:
    return sorted(set(data) - set(serializer.fields)) if isinstance(data, dict) else []


def _weiger_onbekend(data: Any, serializer: serializers.Serializer) -> None:
    """Gesloten lijst (ADR-0002): een onbekend veld is 400, geen stille wijziging. Een oud open
    scherm stuurt nog het stuksgewicht (R16e): dan moet het recept opnieuw geladen worden."""
    onbekend = _onbekend(data, serializer)
    if onbekend:
        # Een dict: in ``to_internal_value`` maakt DRF er geen veldfout van (zoals bij ``validate``).
        raise serializers.ValidationError(
            {api_settings.NON_FIELD_ERRORS_KEY: [_melding_onbekend(onbekend)]}
        )


def _melding_onbekend(onbekend: list[str]) -> str:
    # Bestaande catalogustekst; de veldnamen erbij voor wie een API aanroept.
    return (
        "Onbekend veld: "
        + ", ".join(onbekend)
        + ". "
        + _("Recept is intussen gewijzigd - herlaad de pagina")
    )


class RecipeOpslaanSerializer(serializers.Serializer):  # type: ignore[misc]
    """Validate POST /recipes/api/recipes/<id>/opslaan/ (R12a): structuur en productie samen,
    dezelfde body als het voorbeeld. Gesloten lijst: een onbekend veld, ook in een deel, is 400.
    Verlies: de sleutel met ``null`` (of leeg) = volgt de standaard, afwezig = ongewijzigd."""

    structuur = RecipeStructureUpdateSerializer(required=False, allow_null=True)
    productie = RecipeProductionUpdateSerializer(required=False, allow_null=True)
    # Alleen productie (geen structuur): de stale-write-guard staat dan op het hoogste niveau.
    loaded_updated_at = serializers.DateTimeField(required=False)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        data = self.initial_data
        onbekend = _onbekend(data, self)
        for deel in ("structuur", "productie"):
            onbekend += [f"{deel}.{v}" for v in _onbekend(data.get(deel), self.fields[deel])]
        if onbekend:
            raise serializers.ValidationError(_melding_onbekend(onbekend))
        if not attrs.get("structuur") and not attrs.get("productie"):
            raise serializers.ValidationError(_("Minimaal 1 veld vereist (productie of voorraad)."))
        if not attrs.get("structuur") and not attrs.get("loaded_updated_at"):
            raise serializers.ValidationError(
                "loaded_updated_at ontbreekt (stale-write-guard): herlaad de pagina"
            )
        return attrs

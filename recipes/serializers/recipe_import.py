"""Serializers voor de recepten-import: upload (voordeur) + review-bewerkingen.

`RecipeImportUploadSerializer` valideert het bronbestand + doel-tenant.
`ReviewEditSerializer` is de buitendeur van de review-bewerkingen (veld-correctie,
vlag-resolutie, naam-conflict): `action` bepaalt welke velden verplicht zijn.
ADR-0002: de view bindt hieraan, leest nooit zelf `request.data`.
"""

from __future__ import annotations

import os
from typing import Any, ClassVar

from rest_framework import serializers

from core.models import Tenant
from core.validators import validate_recipe_upload
from core.xlsx_limits import XlsxError
from core.xlsx_process import extract_xlsx
from recipes.constants import ComponentRole
from recipes.models_import import RecipeImport, RecipeImportKind
from recipes.services.recipe_import.schema import FLOUR_BASIS, RECIPE_TYPES

MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB
_EXCEL_EXTS = {".xlsx", ".xls"}
_FOTO_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
_PDF_EXTS = {".pdf"}
_KIND_BY_EXT: dict[str, str] = {
    **dict.fromkeys(_EXCEL_EXTS, RecipeImportKind.EXCEL),
    **dict.fromkeys(_FOTO_EXTS, RecipeImportKind.FOTO),
    **dict.fromkeys(_PDF_EXTS, RecipeImportKind.PDF),
}


class RecipeImportUploadSerializer(serializers.Serializer):  # type: ignore[misc]
    """Validate de upload-POST: bronbestand + doel-tenant."""

    source_file = serializers.FileField()
    tenant_id = serializers.IntegerField()

    def validate_source_file(self, value: Any) -> Any:
        ext = os.path.splitext(value.name)[1].lower()
        if ext not in _KIND_BY_EXT:
            raise serializers.ValidationError(
                "Niet-ondersteund bestandstype; gebruik Excel, foto of PDF."
            )
        if value.size > MAX_UPLOAD_BYTES:
            raise serializers.ValidationError("Bestand te groot (max 25 MB).")
        # Buitendeur: controleer de werkelijke inhoud (magic bytes), niet de extensie.
        validate_recipe_upload(value)
        if ext in _EXCEL_EXTS:
            if ext == ".xls":
                raise serializers.ValidationError(
                    "Sla dit Excelbestand op als .xlsx en probeer opnieuw."
                )
            try:
                extract_xlsx(value)
            except XlsxError as exc:
                raise serializers.ValidationError(str(exc)) from exc
        return value

    def validate_tenant_id(self, value: int) -> int:
        if not Tenant.objects.filter(pk=value).exists():
            raise serializers.ValidationError("Onbekende bakkerij.")
        return value

    def create(self, validated_data: dict[str, Any]) -> RecipeImport:
        source_file = validated_data["source_file"]
        ext = os.path.splitext(source_file.name)[1].lower()
        tenant = Tenant.objects.get(pk=validated_data["tenant_id"])
        return RecipeImport.objects.create(
            tenant=tenant,
            source_file=source_file,
            source_filename=source_file.name,
            kind=_KIND_BY_EXT[ext],
            created_by=validated_data.get("created_by"),
        )


_EDIT_ACTIONS = (
    "edit_ingredient",
    "edit_component_ingredient",
    "resolve_flag",
    "resolve_conflict",
    "resolve_component_conflict",
    "mark_soak",
    "mark_component_soak",
    "link_existing",
    "take_over_dough",
    "move_under",
    "group_to_component",
    "group_component_to_subrecipe",
    "delete_ingredients",
    "delete_component_ingredients",
    "delete_child",
    "set_opbrengst",
)
_CONFLICT_RESOLUTIONS = ("skip", "rename", "link")


class ReviewEditSerializer(serializers.Serializer):  # type: ignore[misc]
    """Valideert een review-bewerking; `action` bepaalt welke velden verplicht zijn."""

    action = serializers.ChoiceField(choices=_EDIT_ACTIONS)
    # edit_ingredient
    recipe_index = serializers.IntegerField(required=False, min_value=0)
    ingredient_index = serializers.IntegerField(required=False, min_value=0)
    percentage = serializers.FloatField(required=False)
    amount_grams = serializers.FloatField(required=False)
    ingredient_name = serializers.CharField(required=False)
    is_flour = serializers.BooleanField(required=False)
    # resolve_flag
    flag_index = serializers.IntegerField(required=False, min_value=0)
    resolution = serializers.CharField(required=False)
    # resolve_conflict
    conflict_resolution = serializers.ChoiceField(choices=_CONFLICT_RESOLUTIONS, required=False)
    new_name = serializers.CharField(required=False)
    # mark_soak (weekwater-markering, telt niet mee voor de werkende hydratatie)
    is_soak = serializers.BooleanField(required=False)
    # link_existing (COMMIT_5): koppel een child aan een bestaand tenant-recept (geen dubbele)
    child_name = serializers.CharField(required=False)
    existing_recipe_id = serializers.IntegerField(required=False, min_value=1)
    # move_under (nesting-COMMIT_4): zet een knoop onder een andere ouder (recept of component)
    new_parent_name = serializers.CharField(required=False)
    # group_to_component: voeg geselecteerde hoofdrecept-regels samen tot een nieuw subrecept.
    # component_name dient bij de subrecept-acties (edit/mark/group/delete_component) als
    # locator (welk subrecept), bij group_to_component als de naam van het NIEUWE subrecept.
    ingredient_indices = serializers.ListField(
        child=serializers.IntegerField(min_value=0), required=False, allow_empty=False
    )
    component_name = serializers.CharField(required=False)
    # group_component_to_subrecipe: de naam van het NIEUWE geneste subrecept (component_name is
    # daar de bron-subrecept-locator, dus de nieuwe naam krijgt een eigen veld).
    new_component_name = serializers.CharField(required=False)
    # group_to_component: de rol van het nieuwe subrecept - voorbereiding (voordeeg, default)
    # of afwerking (toevoeging/topping: zaden over een brood, een laklaag). Spiegelt de twee
    # knoppen in de recept-editor; confirm mapt afwerking -> categorie Afwerking.
    component_role = serializers.ChoiceField(
        choices=[ComponentRole.VOORBEREIDING, ComponentRole.AFWERKING], required=False
    )
    # set_opbrengst (batch-opbrengst COMMIT_7): de door de bakker bevestigde opbrengst in
    # stuks; null/afwezig = leegmaken (geen batch). 0/negatief weert de voordeur (min_value),
    # zodat er nooit een onbruikbare bevestiging op de node landt.
    batch_yield = serializers.IntegerField(required=False, allow_null=True, min_value=1)

    def validate_percentage(self, value: float) -> float:
        if value <= 0:
            raise serializers.ValidationError("Percentage moet groter dan 0 zijn.")
        return value

    def validate_amount_grams(self, value: float) -> float:
        if value <= 0:
            raise serializers.ValidationError("Grammen moeten groter dan 0 zijn.")
        return value

    def validate_ingredient_name(self, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise serializers.ValidationError("Ingredient-naam mag niet leeg zijn.")
        return stripped

    def validate_new_name(self, value: str) -> str:
        # Buitendeur voor de rename-naam (recept- én component-conflict): leeg/whitespace
        # weert hier, zodat een hernoemen nooit met een lege naam de service in glijdt.
        stripped = value.strip()
        if not stripped:
            raise serializers.ValidationError("Nieuwe naam mag niet leeg zijn.")
        return stripped

    def validate_new_parent_name(self, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise serializers.ValidationError("Doel-ouder mag niet leeg zijn.")
        return stripped

    def validate_component_name(self, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise serializers.ValidationError("Subrecept-naam mag niet leeg zijn.")
        return stripped

    def validate_new_component_name(self, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise serializers.ValidationError("Naam voor het nieuwe subrecept mag niet leeg zijn.")
        return stripped

    # Verplichte sleutels per actie. De buitendeur eist alleen AANWEZIGHEID; resolutie,
    # tenant-eigendom, index-bereik en naam-botsingen zijn het fail-closed vangnet in de
    # service (ADR-0002) - de serializer heeft geen tenant-context. Component-acties zijn
    # geadresseerd op component_name/child_name i.p.v. recipe_index.
    # (Tabel i.p.v. elif-keten: radon-gate, gedrag identiek.)
    _REQUIRED_BY_ACTION: ClassVar[dict[str, tuple[str, ...]]] = {
        "edit_ingredient": ("recipe_index", "ingredient_index"),
        "edit_component_ingredient": ("component_name", "ingredient_index"),
        "resolve_flag": ("flag_index", "resolution"),
        "resolve_conflict": ("recipe_index", "conflict_resolution"),
        "resolve_component_conflict": ("component_name", "conflict_resolution"),
        "mark_soak": ("recipe_index", "ingredient_index", "is_soak"),
        "mark_component_soak": ("component_name", "ingredient_index", "is_soak"),
        "link_existing": ("child_name", "existing_recipe_id"),
        "take_over_dough": ("recipe_index", "existing_recipe_id"),
        "move_under": ("child_name", "new_parent_name"),
        "group_to_component": ("recipe_index", "ingredient_indices", "component_name"),
        "group_component_to_subrecipe": (
            "component_name",
            "ingredient_indices",
            "new_component_name",
        ),
        "delete_ingredients": ("recipe_index", "ingredient_indices"),
        "delete_component_ingredients": ("component_name", "ingredient_indices"),
        "delete_child": ("child_name",),
        # batch_yield zelf is optioneel: afwezig/null = leegmaken (geen batch).
        "set_opbrengst": ("recipe_index",),
    }

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        action = attrs["action"]
        self._require(attrs, *self._REQUIRED_BY_ACTION.get(action, ()))
        if action in ("edit_ingredient", "edit_component_ingredient"):
            self._validate_ingredient_edit_fields(attrs)
        if action in ("resolve_conflict", "resolve_component_conflict") and (
            attrs["conflict_resolution"] == "rename" and not attrs.get("new_name")
        ):
            raise serializers.ValidationError("Hernoemen vereist een nieuwe naam.")
        return attrs

    @staticmethod
    def _validate_ingredient_edit_fields(attrs: dict[str, Any]) -> None:
        """Gedeelde veld-eis voor edit_ingredient + edit_component_ingredient: minstens één
        te wijzigen veld, en percentage XOR amount_grams (een %-edit wordt intern al een
        gram-edit, dus allebei is dubbelzinnig)."""
        edit_fields = ("percentage", "amount_grams", "ingredient_name", "is_flour")
        if not any(field in attrs for field in edit_fields):
            raise serializers.ValidationError("Geef minstens een te wijzigen veld.")
        if "percentage" in attrs and "amount_grams" in attrs:
            raise serializers.ValidationError("Geef percentage OF grammen, niet allebei.")

    @staticmethod
    def _require(attrs: dict[str, Any], *keys: str) -> None:
        missing = [key for key in keys if key not in attrs]
        if missing:
            raise serializers.ValidationError(f"Verplicht voor deze actie: {', '.join(missing)}.")


class ConfirmImportSerializer(serializers.Serializer):  # type: ignore[misc]
    """Dunne buitendeur voor het confirm-endpoint: optioneel welke recepten."""

    recipe_indices = serializers.ListField(
        child=serializers.IntegerField(min_value=0), required=False
    )


class RecipeImportLinkProductSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur voor het klaar-scherm: koppel een aangemaakt hoofdrecept aan bestaande
    producten. De tenant-eigendom van recept + producten is het fail-closed vangnet in de
    service (ADR-0002): de buitendeur eist aanwezigheid + een niet-lege keuze."""

    recipe_id = serializers.IntegerField(min_value=1)
    product_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1), allow_empty=False
    )
    # "Allergenen en ingredienten overnemen?" - aan = de recept-allergenen + ingredienten-tekst
    # overschrijven die van het product (sync); uit = alleen de recept-koppeling, product-eigen
    # allergenen/tekst blijven staan. Default aan, zodat het meestal in 1 keer goed staat.
    sync_content = serializers.BooleanField(required=False, default=True)


class ConfirmConventionSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur voor het bevestigen van een conventie-profiel (kennisbank-8b).

    `summary` is verplicht en niet-leeg (buitendeur-laag); de service is het tweede,
    fail-closed vangnet. `flour_basis`/`recipe_type` zijn de gestructureerde hint.
    """

    summary = serializers.CharField(max_length=2000)
    flour_basis = serializers.ChoiceField(
        choices=list(FLOUR_BASIS), required=False, allow_blank=True, default=""
    )
    recipe_type = serializers.ChoiceField(
        choices=list(RECIPE_TYPES), required=False, allow_blank=True, default=""
    )

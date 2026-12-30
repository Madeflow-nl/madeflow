"""
Admin configuration for the recipes app.
"""

from __future__ import annotations

from typing import Any

from django.contrib import admin

from core.admin import TenantFilteredAdminMixin

from .models import (
    Ingredient,
    PreparationStep,
    Recipe,
    RecipeCategory,
    RecipeComposition,
    RecipeIngredient,
)
from .services.calc.schrijf import KOPPEL_VELDEN, RECEPT_VELDEN, REGEL_VELDEN


class _AlleenLezenInline:
    """Regels en koppels alleen tonen: ze gaan via de vorm (ADR-0028, R11c), niet via de admin."""

    extra = 0
    can_delete = False

    def has_add_permission(self, request: Any, obj: Any = None) -> bool:
        return False

    def has_change_permission(self, request: Any, obj: Any = None) -> bool:
        return False

    def has_delete_permission(self, request: Any, obj: Any = None) -> bool:
        return False


class RecipeIngredientInline(_AlleenLezenInline, admin.TabularInline[RecipeIngredient, Recipe]):
    """Inline admin for RecipeIngredient within Recipe (alleen-lezen)."""

    model = RecipeIngredient
    fields = ("ingredient", *REGEL_VELDEN)
    readonly_fields = ("ingredient", *REGEL_VELDEN)


class PreparationStepInline(admin.TabularInline[PreparationStep, Recipe]):
    """Inline admin for PreparationStep within Recipe."""

    model = PreparationStep
    extra = 0
    fields = ["instruction", "duration_minutes", "temperature", "display_order"]


class RecipeCompositionInline(_AlleenLezenInline, admin.TabularInline[RecipeComposition, Recipe]):
    """Inline admin for RecipeComposition within Recipe (alleen-lezen)."""

    model = RecipeComposition
    fk_name = "parent_recipe"
    fields = ("child_recipe", *KOPPEL_VELDEN, "rekenwijze")
    readonly_fields = ("child_recipe", *KOPPEL_VELDEN, "rekenwijze")


@admin.register(RecipeCategory)
class RecipeCategoryAdmin(TenantFilteredAdminMixin, admin.ModelAdmin[RecipeCategory]):
    """Admin for RecipeCategory model."""

    list_display = ["name", "color", "display_order", "tenant"]
    search_fields = ["name"]
    list_filter = ["tenant"]
    ordering = ["display_order", "name"]


@admin.register(Ingredient)
class IngredientAdmin(TenantFilteredAdminMixin, admin.ModelAdmin[Ingredient]):
    """Admin for Ingredient model."""

    list_display = ["name", "category", "unit", "is_organic", "is_active", "last_used_at", "tenant"]
    list_filter = ["category", "is_organic", "is_active", "tenant"]
    search_fields = ["name"]
    ordering = ["name"]
    readonly_fields = ["created_at", "updated_at", "last_used_at"]
    autocomplete_fields = ["telt_in_massabalans_als"]


@admin.register(Recipe)
class RecipeAdmin(TenantFilteredAdminMixin, admin.ModelAdmin[Recipe]):
    """Admin for Recipe model."""

    list_display = [
        "name",
        "category",
        "prep_time_hours",
        "final_weight",
        "production_loss",
        "bake_loss",
        "is_active",
        "tenant",
    ]
    list_filter = ["category", "is_active", "tenant"]
    search_fields = ["name"]
    ordering = ["name"]
    inlines = [RecipeIngredientInline, RecipeCompositionInline, PreparationStepInline]
    # De rekenvelden alleen-lezen: de server zet ze via de vorm (ADR-0027, ADR-0028, R11c).
    readonly_fields = ["created_at", "updated_at", *RECEPT_VELDEN]

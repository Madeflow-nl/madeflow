from __future__ import annotations

from typing import Any

from django.contrib import admin
from django.http import HttpRequest

from core.admin import TenantFilteredAdminMixin

from .models import Leveringsregel, Supplier, SupplierIngredientAlias


@admin.register(Supplier)
class SupplierAdmin(TenantFilteredAdminMixin, admin.ModelAdmin[Supplier]):
    """Admin voor Supplier (leverancier)."""

    list_display = ["name", "skal_number", "leverdatum_bron", "is_active", "tenant"]
    list_filter = ["is_active", "leverdatum_bron", "tenant"]
    search_fields = ["name", "skal_number"]
    ordering = ["name"]
    readonly_fields = ["created_at", "updated_at"]


class _ReadOnlyAdminMixin:
    """Read-only inspectie-viewer.

    Leveringsregel/SupplierIngredientAlias hebben geen directe ``tenant``-FK (scoping
    loopt via de parent Levering/Supplier), dus ``TenantFilteredAdminMixin`` zou hier
    niet filteren. Read-only houden voorkomt per ongeluk tenant-overschrijdend bewerken
    via admin; de velden blijven wel leesbaar voor inspectie/debug.
    """

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False


@admin.register(Leveringsregel)
class LeveringsregelAdmin(_ReadOnlyAdminMixin, admin.ModelAdmin[Leveringsregel]):
    """Read-only inspectie van pakbonregels (incl. nettogewicht + prijsvelden)."""

    list_display = [
        "ruwe_naam",
        "hoeveelheid",
        "eenheid",
        "netto_gewicht_g",
        "inkoopprijs",
        "prijs_soort",
        "is_organic",
        "levering",
    ]
    list_filter = ["is_organic", "prijs_soort"]
    search_fields = ["ruwe_naam"]


@admin.register(SupplierIngredientAlias)
class SupplierIngredientAliasAdmin(_ReadOnlyAdminMixin, admin.ModelAdmin[SupplierIngredientAlias]):
    """Read-only inspectie van de geleerde leverancier-aliassen (incl. inhoud-per-stuk)."""

    list_display = [
        "ruwe_naam_norm",
        "supplier",
        "ingredient",
        "inhoud_per_stuk",
        "inhoud_eenheid",
        "updated_at",
    ]
    search_fields = ["ruwe_naam_norm"]

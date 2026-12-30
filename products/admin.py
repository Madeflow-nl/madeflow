"""
Admin interface for product models.
"""

from __future__ import annotations

from django.contrib import admin, messages
from django.http import HttpRequest

from core.admin import TenantFilteredAdminMixin
from core.allergen_service import check_allergen_hints

from .forms import ProductAdminForm
from .models import Product, ProductCategory, ProductChangeLog, ProductOption


class ProductOptionInline(admin.TabularInline[ProductOption, Product]):
    """Inline for ProductOption on ProductAdmin."""

    model = ProductOption
    extra = 0


class ProductChangeLogInline(admin.TabularInline[ProductChangeLog, Product]):
    """Readonly inline for ProductChangeLog on ProductAdmin."""

    model = ProductChangeLog
    extra = 0
    readonly_fields = ["user", "action", "changes", "created_at"]
    can_delete = False

    def has_add_permission(self, request: HttpRequest, obj: Product | None = None) -> bool:
        return False


@admin.register(ProductCategory)
class ProductCategoryAdmin(TenantFilteredAdminMixin, admin.ModelAdmin[ProductCategory]):
    """Admin interface for ProductCategory."""

    list_display = ["name", "show_in_webshop", "show_in_pos", "display_order", "is_active"]
    list_editable = ["show_in_webshop", "show_in_pos", "display_order", "is_active"]
    list_filter = ["show_in_webshop", "show_in_pos", "is_active"]
    search_fields = ["name"]
    prepopulated_fields = {"slug": ("name",)}


@admin.register(Product)
class ProductAdmin(TenantFilteredAdminMixin, admin.ModelAdmin[Product]):
    """Admin interface for Product."""

    form = ProductAdminForm
    list_display = ["name", "sku", "is_active", "is_archived", "parent", "created_at"]
    list_filter = ["is_active", "is_archived", "categories", "created_at"]
    search_fields = ["name", "sku"]
    ordering = ["name"]
    # hele_batches: alleen de schrijver zet hem (COMMIT_R14a, slot 2).
    readonly_fields = ["created_at", "updated_at", "hele_batches"]
    filter_horizontal = ["categories"]
    inlines = [ProductOptionInline, ProductChangeLogInline]

    fieldsets = (
        (
            None,
            {
                "fields": (
                    "name",
                    "sku",
                    "short_description",
                    "description",
                    "is_active",
                    "is_archived",
                    "image",
                    "image_secondary",
                    "badge_type",
                    "rating_score",
                    "rating_count",
                ),
            },
        ),
        (
            "Varianten & recept",
            {
                "fields": (
                    "parent",
                    "variant_name",
                    "recipe",
                    "hele_batches",
                ),
            },
        ),
        (
            "Productinformatie",
            {
                "fields": (
                    "ingredients_text",
                    "allergens",
                    "weight_grams",
                    "weight_display",
                    "tags",
                ),
                "description": (
                    "Informatie die in de product detail drawer wordt getoond. "
                    "Alle velden zijn optioneel."
                ),
            },
        ),
        (
            "Prijzen & categorieën",
            {
                "fields": (
                    "vat_category",
                    "is_shipping_fee",
                    "categories",
                ),
            },
        ),
        (
            "Metadata",
            {
                "fields": ("created_at", "updated_at"),
            },
        ),
    )

    def save_model(
        self,
        request: HttpRequest,
        obj: Product,
        form: ProductAdminForm,
        change: bool,
    ) -> None:
        """Save product and show allergen hint warnings."""
        super().save_model(request, obj, form, change)
        self._show_allergen_hints(request, obj)

    def _show_allergen_hints(self, request: HttpRequest, obj: Product) -> None:
        """Show allergen hint-check warnings as admin messages."""
        if not obj.ingredients_text:
            return
        hints = check_allergen_hints(obj.ingredients_text, obj.allergens)
        for hint in hints:
            if hint.direction == "missing":
                messages.warning(request, f"⚠ Allergeen-hint: {hint.hint}")
            elif hint.direction == "extra":
                messages.info(request, f"ℹ Allergeen-hint: {hint.hint}")

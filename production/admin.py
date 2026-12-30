"""
Admin interface for production models.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.contrib import admin
from django.db.models import QuerySet
from django.http import HttpRequest

from core.admin import TenantFilteredAdminMixin

from .models import ProductionBatch, StockProduction

if TYPE_CHECKING:
    pass


@admin.register(ProductionBatch)
class ProductionBatchAdmin(TenantFilteredAdminMixin, admin.ModelAdmin[ProductionBatch]):
    """Admin interface for ProductionBatch."""

    list_display = [
        "pickup_date",
        "pickup_location",
        "is_locked",
        "locked_at",
        "locked_by",
        "created_at",
    ]
    list_filter = ["is_locked", "pickup_date", "pickup_location", "locked_at"]
    search_fields = ["pickup_location__name", "locked_by__username"]
    ordering = ["-pickup_date", "pickup_location"]
    readonly_fields = ["created_at", "updated_at"]
    date_hierarchy = "pickup_date"

    fieldsets = (
        ("Batch Information", {"fields": ("pickup_date", "pickup_location")}),
        (
            "Locking",
            {
                "fields": ("is_locked", "locked_at", "locked_by"),
                "description": "Locked batches freeze production totals. New orders create adjustments instead of recalculating.",
            },
        ),
        ("Timestamps", {"fields": ("created_at", "updated_at"), "classes": ("collapse",)}),
    )

    actions = ["lock_batch", "unlock_batch"]

    @admin.action(description="Lock selected batches")
    def lock_batch(self, request: HttpRequest, queryset: QuerySet[ProductionBatch]) -> None:
        """Lock selected batches."""
        count = 0
        for batch in queryset:
            if not batch.is_locked:
                batch.lock(request.user)  # type: ignore[arg-type]
                count += 1
        self.message_user(request, f"{count} batch(es) locked successfully.")

    @admin.action(description="Unlock selected batches")
    def unlock_batch(self, request: HttpRequest, queryset: QuerySet[ProductionBatch]) -> None:
        """Unlock selected batches."""
        count = 0
        for batch in queryset:
            if batch.is_locked:
                batch.unlock()
                count += 1
        self.message_user(request, f"{count} batch(es) unlocked successfully.")


@admin.register(StockProduction)
class StockProductionAdmin(TenantFilteredAdminMixin, admin.ModelAdmin[StockProduction]):
    """Admin interface for StockProduction."""

    list_display = [
        "production_date",
        "product",
        "quantity",
        "note",
        "created_at",
    ]
    list_filter = ["production_date", "product"]
    search_fields = ["product__name", "product__sku", "note"]
    ordering = ["-production_date", "product__name"]
    readonly_fields = ["created_at", "updated_at"]
    date_hierarchy = "production_date"
    autocomplete_fields = ["product"]

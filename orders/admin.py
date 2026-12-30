"""
Admin interface for order models.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.contrib import admin, messages
from django.db.models import QuerySet
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.html import format_html

from core.admin import TenantFilteredAdminMixin

from .models import (
    AccountingConfig,
    AccountingSyncLog,
    DailyRevenue,
    Order,
    OrderLine,
    PickupLocation,
)

if TYPE_CHECKING:
    pass


@admin.register(PickupLocation)
class PickupLocationAdmin(TenantFilteredAdminMixin, admin.ModelAdmin[PickupLocation]):
    """Admin interface for PickupLocation."""

    list_display = ["name", "type", "is_active", "has_image", "created_at"]
    list_filter = ["type", "is_active", "created_at"]
    search_fields = ["name", "address"]
    ordering = ["name"]
    readonly_fields = ["created_at", "updated_at"]
    fieldsets = [
        (None, {"fields": ["name", "type", "is_active"]}),
        ("Locatie", {"fields": ["address", "phone", "opening_hours", "open_days"]}),
        ("Afbeelding", {"fields": ["image"]}),
        ("Metadata", {"fields": ["created_at", "updated_at"], "classes": ["collapse"]}),
    ]

    @admin.display(boolean=True, description="Foto")
    def has_image(self, obj: PickupLocation) -> bool:
        """Show whether location has an image."""
        return bool(obj.image)


class OrderLineInline(admin.TabularInline[OrderLine, Order]):
    """Inline admin for OrderLine."""

    model = OrderLine
    extra = 0
    readonly_fields = ["total_price", "created_at", "updated_at"]
    fields = ["product", "quantity", "unit_price", "total_price"]


@admin.register(Order)
class OrderAdmin(TenantFilteredAdminMixin, admin.ModelAdmin[Order]):
    """Admin interface for Order."""

    list_display = [
        "order_number_link",
        "customer_display",
        "pickup_date",
        "pickup_location",
        "status",
        "total",
        "order_date",
    ]
    list_display_links = None  # Using custom link method instead
    list_filter = ["status", "pickup_date", "pickup_location", "order_date"]
    search_fields = ["order_number", "customer__name", "customer__email", "notes"]
    ordering = ["-pickup_date", "-order_date"]
    readonly_fields = ["created_at", "updated_at"]
    inlines = [OrderLineInline]
    date_hierarchy = "pickup_date"
    actions = ["print_packing_slips"]

    class Media:
        css = {"all": ("css/admin_changelist.css",)}
        js = ("js/admin_changelist.js",)

    @admin.action(description="📄 Pakbonnen printen")
    def print_packing_slips(
        self, request: HttpRequest, queryset: QuerySet[Order]
    ) -> HttpResponseRedirect | None:
        """
        Admin action to print packing slips for selected orders.
        Redirects to batch_packing_slips view with selected order IDs.
        """
        order_ids = list(queryset.values_list("id", flat=True))
        if not order_ids:
            messages.warning(request, "No orders selected.")
            return None

        from django.urls import reverse

        url = reverse("orders:batch_packing_slips")
        order_ids_str = ",".join(str(oid) for oid in order_ids)
        return redirect(f"{url}?order_ids={order_ids_str}")

    fieldsets = (
        (
            "Order Information",
            {"fields": ("order_number", "customer", "status", "order_date", "total")},
        ),
        (
            "Pickup Information",
            {
                "fields": ("pickup_date", "pickup_location"),
                "description": "pickup_date is the PRIMARY date for planning and production",
            },
        ),
        ("Additional", {"fields": ("notes", "created_at", "updated_at"), "classes": ("collapse",)}),
    )

    def changelist_view(
        self, request: HttpRequest, extra_context: dict[str, Any] | None = None
    ) -> HttpResponse:
        """Override changelist view."""
        extra_context = extra_context or {}
        return super().changelist_view(request, extra_context)

    @admin.display(description="Order Number", ordering="order_number")
    def order_number_link(self, obj: Order) -> str:
        """Display order_number as accessible link with data-row-link attribute."""
        url = reverse("admin:orders_order_change", args=[obj.pk])
        display_value = obj.order_number or str(obj.pk)
        return format_html('<a href="{}" data-row-link>{}</a>', url, display_value)

    @admin.display(description="Customer", ordering="customer__name")
    def customer_display(self, obj: Order) -> str:
        """
        Display the customer label for the Orders changelist with B2B/B2C-aware
        resolution rules.

        Priority:
        1) obj.billing_company   -> company name for B2B (if non-empty)
        2) obj.billing_name      -> contact person from billing (if non-empty)
        3) obj.customer.name     -> stored customer name (if available)
        4) "-"                   -> explicit fallback (do NOT infer from email)
        """
        # 1) Prefer denormalized billing company on Order
        billing_company = (obj.billing_company or "").strip()
        if billing_company:
            return billing_company

        # 2) Then prefer denormalized billing contact name on Order
        billing_name = (getattr(obj, "billing_name", "") or "").strip()
        if billing_name:
            return billing_name

        # 3) Fallback to Customer.name (legacy name stored on Customer)
        customer = obj.customer
        if customer is not None:
            customer_name = (getattr(customer, "name", "") or "").strip()
            if customer_name:
                return customer_name

        # 4) Final explicit fallback – do not guess from email or other fields
        return "-"


@admin.register(OrderLine)
class OrderLineAdmin(admin.ModelAdmin[OrderLine]):
    """Admin interface for OrderLine."""

    list_display = ["order", "product", "quantity", "unit_price", "total_price"]
    list_filter = ["order__pickup_date", "order__status"]
    search_fields = ["order__order_number", "product__name"]
    ordering = ["order", "id"]
    readonly_fields = ["total_price", "created_at", "updated_at"]

    def get_model_perms(self, request: HttpRequest) -> dict[str, bool]:
        return {}


@admin.register(AccountingConfig)
class AccountingConfigAdmin(admin.ModelAdmin["AccountingConfig"]):
    """Admin for AccountingConfig."""

    list_display = ("tenant", "provider", "is_active", "last_sync_at")
    list_filter = ("provider", "is_active")
    readonly_fields = ("created_at", "updated_at", "last_sync_at")


@admin.register(AccountingSyncLog)
class AccountingSyncLogAdmin(admin.ModelAdmin["AccountingSyncLog"]):
    """Admin for AccountingSyncLog."""

    list_display = ("invoice", "status", "provider", "record_type", "timestamp")
    list_filter = ("status", "provider", "record_type")
    readonly_fields = ("timestamp",)


@admin.register(DailyRevenue)
class DailyRevenueAdmin(TenantFilteredAdminMixin, admin.ModelAdmin["DailyRevenue"]):
    """Admin for DailyRevenue."""

    list_display = (
        "tenant",
        "date",
        "location",
        "is_correction",
        "total_incl_vat",
        "accounting_sync_status",
    )
    list_filter = ("tenant", "accounting_sync_status", "is_correction")
    readonly_fields = ("created_at", "updated_at")

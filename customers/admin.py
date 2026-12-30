"""
Admin interface for customer models.
"""

from __future__ import annotations

from django.contrib import admin
from django.urls import reverse
from django.utils.html import format_html

from core.admin import TenantFilteredAdminMixin

from .models import Address, Customer


class AddressInline(admin.StackedInline[Address, Customer]):
    """Inline admin for Address."""

    model = Address
    extra = 0
    max_num = 2
    fields = [
        "kind",
        "company",
        "first_name",
        "last_name",
        "email",
        "phone",
        "address_1",
        "address_2",
        "postcode",
        "city",
        "country",
        "created_at",
        "updated_at",
    ]
    readonly_fields = ["kind", "created_at", "updated_at"]


@admin.register(Customer)
class CustomerAdmin(TenantFilteredAdminMixin, admin.ModelAdmin[Customer]):
    """Admin interface for Customer."""

    list_display = ["name_link", "email", "phone", "created_at"]
    list_display_links = None  # Using custom link method instead
    list_filter = ["created_at"]
    search_fields = ["name", "email", "phone"]
    ordering = ["name"]
    readonly_fields = ["created_at", "updated_at"]
    inlines = [AddressInline]
    fieldsets = (
        ("Klantgegevens", {"fields": ("name", "email", "phone", "price_category")}),
        ("Metadata", {"fields": ("created_at", "updated_at"), "classes": ("collapse",)}),
    )

    class Media:
        css = {"all": ("css/admin_changelist.css",)}
        js = ("js/admin_changelist.js",)

    @admin.display(description="Name", ordering="name")
    def name_link(self, obj: Customer) -> str:
        """Display name as accessible link with data-row-link attribute."""
        url = reverse("admin:customers_customer_change", args=[obj.pk])
        return format_html('<a href="{}" data-row-link>{}</a>', url, obj.name or "-")

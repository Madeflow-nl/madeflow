from __future__ import annotations

from django.contrib import admin

from accounts.models import CustomerAccount
from core.admin import TenantFilteredAdminMixin


@admin.register(CustomerAccount)
class CustomerAccountAdmin(TenantFilteredAdminMixin, admin.ModelAdmin[CustomerAccount]):
    list_display = [
        "user",
        "customer",
        "tenant",
        "is_active",
        "allows_on_account",
        "payment_term_days",
        "reminder_days",
        "created_at",
    ]
    list_filter = ["is_active", "allows_on_account", "tenant"]
    search_fields = ["user__username", "user__email", "customer__name"]
    readonly_fields = ["created_at", "updated_at", "reminder_unsubscribe_token"]

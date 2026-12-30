"""
Admin configuration for payments app.
"""

from django.contrib import admin

from core.admin import TenantFilteredAdminMixin
from payments.models import Payment


@admin.register(Payment)
class PaymentAdmin(TenantFilteredAdminMixin, admin.ModelAdmin[Payment]):
    """Admin interface for Payment model."""

    list_display = ("order", "status", "amount", "method", "created_at")
    list_filter = ("status", "method")
    readonly_fields = (
        "mollie_payment_id",
        "paid_at",
        "metadata",
        "created_at",
        "updated_at",
    )
    search_fields = ("mollie_payment_id", "order__order_number")
    raw_id_fields = ("order",)

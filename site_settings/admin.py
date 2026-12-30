"""
Admin interface for site settings models.
"""

from __future__ import annotations

from typing import Any

from django.contrib import admin
from django.forms import ModelForm
from django.http import HttpRequest, HttpResponse

from .models import BakerySettings


class BakerySettingsForm(ModelForm[BakerySettings]):
    """Custom form for BakerySettings to handle singleton behavior."""

    class Meta:
        model = BakerySettings
        fields = "__all__"

    def clean(self) -> dict[str, Any]:
        """Prevent creating multiple instances."""
        cleaned_data = super().clean()
        # The model's clean() method will handle validation
        return cleaned_data or {}


@admin.register(BakerySettings)
class BakerySettingsAdmin(admin.ModelAdmin[BakerySettings]):
    """Admin interface for BakerySettings (singleton)."""

    form = BakerySettingsForm

    fieldsets = (
        (
            "Bakkerij",
            {
                "fields": (
                    "bakery_name",
                    "address_line1",
                    "address_line2",
                    "postcode",
                    "city",
                    "country",
                )
            },
        ),
        ("Contact", {"fields": ("phone", "email")}),
        (
            "Footer teksten",
            {
                "fields": ("footer_left_title", "footer_right_text"),
                "description": (
                    "footer_left_title: Titel voor de linkerkolom in de footer "
                    "(standaard wordt bakery_name gebruikt indien leeg).\n"
                    "footer_right_text: Tekst voor de rechterkolom (bijv. SKAL-certificering, BTW-notice)."
                ),
            },
        ),
        ("Logo", {"fields": ("logo",)}),
        ("Metadata", {"fields": ("created_at", "updated_at"), "classes": ("collapse",)}),
    )

    readonly_fields = ("created_at", "updated_at")

    def has_add_permission(self, request: HttpRequest) -> bool:
        """Disable "Add" button if tenant already has an instance."""
        try:
            tenant = getattr(request, "tenant", None)
            if tenant:
                return not BakerySettings.objects.filter(tenant=tenant).exists()
            return not BakerySettings.objects.exists()
        except Exception:
            # Table doesn't exist yet (migrations not run)
            return True

    def has_delete_permission(
        self, request: HttpRequest, obj: BakerySettings | None = None
    ) -> bool:
        """Disable delete to maintain one-per-tenant."""
        return False

    def changelist_view(
        self, request: HttpRequest, extra_context: dict[str, Any] | None = None
    ) -> HttpResponse:
        """Redirect to edit view if tenant instance exists, otherwise create."""
        try:
            tenant = getattr(request, "tenant", None)
            if tenant:
                instance = BakerySettings.objects.filter(tenant=tenant).first()
            else:
                instance = BakerySettings.objects.first()
            if instance is not None:
                from django.shortcuts import redirect
                from django.urls import reverse

                return redirect(
                    reverse("admin:site_settings_bakerysettings_change", args=[instance.pk])
                )
        except Exception:
            # Table doesn't exist yet (migrations not run)
            pass
        return super().changelist_view(request, extra_context)

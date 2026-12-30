"""
Site settings models for bakery configuration.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.core.exceptions import ValidationError
from django.db import models

from core.managers import TenantQuerySet
from core.storage import tenant_upload_path

if TYPE_CHECKING:
    from core.models import Tenant


class BakerySettings(models.Model):
    """
    Per-tenant bakery/company settings.

    One instance per tenant. Use BakerySettings.load(tenant) to get or create.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.OneToOneField(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="bakery_settings",
    )
    bakery_name = models.CharField(max_length=255, help_text="Name of the bakery/company")
    address_line1 = models.CharField(max_length=255, blank=True, help_text="Street address line 1")
    address_line2 = models.CharField(
        max_length=255, blank=True, help_text="Street address line 2 (optional)"
    )
    postcode = models.CharField(max_length=32, blank=True, help_text="Postal code")
    city = models.CharField(max_length=255, blank=True, help_text="City")
    country = models.CharField(
        max_length=2, blank=True, default="NL", help_text="Country code (ISO 3166-1 alpha-2)"
    )
    phone = models.CharField(max_length=50, blank=True, help_text="Phone number")
    email = models.EmailField(blank=True, help_text="Email address")
    footer_left_title = models.CharField(
        max_length=255,
        blank=True,
        help_text="Title for footer left section (defaults to bakery_name if empty)",
    )
    footer_right_text = models.TextField(
        blank=True, help_text="Right column footer text (e.g., SKAL certification info, VAT notice)"
    )
    logo = models.ImageField(
        upload_to=tenant_upload_path("bakery/logo/"),
        blank=True,
        null=True,
        help_text="Bakery logo image",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Bakery Settings"
        verbose_name_plural = "Bakery Settings"

    def __str__(self) -> str:
        return f"Bakery Settings ({self.bakery_name})"

    def clean(self) -> None:
        """Ensure only one instance per tenant exists."""
        if self.tenant_id is not None:
            existing = (
                BakerySettings.objects.filter(tenant_id=self.tenant_id).exclude(pk=self.pk).first()
            )
            if existing is not None:
                raise ValidationError(
                    "Only one BakerySettings instance per tenant is allowed. "
                    "Please edit the existing instance instead."
                )

    @classmethod
    def load(cls, tenant: Tenant) -> BakerySettings:
        """
        Get or create the BakerySettings instance for the given tenant.
        """
        obj, _created = cls.objects.get_or_create(
            tenant=tenant,
            defaults={
                "bakery_name": tenant.name or "Bakkerij Naam",
                "address_line1": "",
                "postcode": "",
                "city": "",
                "country": "NL",
            },
        )
        return obj

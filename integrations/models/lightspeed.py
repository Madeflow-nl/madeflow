"""Lightspeed Retail (X-Series) kassa-koppeling: per-tenant config + product-mapping + sync-log.

Bewust een eigen koppeling, los van ``AccountingConfig``: een bakker kan een
boekhouding EN een kassa hebben (orthogonaal). Het code-patroon (versleutelde
OAuth-tokens via ``enc::``, tenant-scoping) is geleend van de boekhoud-sync.
Zie ``docs/features/lightspeed-koppeling.md``.
"""

from __future__ import annotations

from django.db import models

from core.managers import TenantQuerySet
from core.services.encrypted_credentials import get_secret, set_secret


class LightspeedConfig(models.Model):
    """Lightspeed-koppeling per tenant (OneToOne)."""

    objects = TenantQuerySet.as_manager()

    OAUTH_STATUS_CHOICES = [
        ("", "Niet gekoppeld"),
        ("connected", "Gekoppeld"),
        ("error", "Fout"),
    ]
    TAX_MODE_CHOICES = [
        ("", "Onbekend"),
        ("inclusive", "Prijzen incl. BTW (all_outlets_tax)"),
        ("exclusive", "Prijzen excl. BTW (outlet_taxes)"),
    ]

    tenant = models.OneToOneField(
        "core.Tenant",
        on_delete=models.PROTECT,
        related_name="lightspeed_config",
    )
    domain_prefix = models.CharField(
        max_length=120,
        blank=True,
        default="",
        help_text="Subdomain van de retailer ({domain_prefix}.retail.lightspeed.app); komt uit de OAuth-callback.",
    )
    oauth_credentials = models.JSONField(
        default=dict,
        blank=True,
        help_text=(
            "OAuth-tokens (access/refresh/expires). Secrets zijn Fernet-versleuteld via "
            "core.services.encrypted_credentials (enc::-prefix); niet-secrets plat."
        ),
    )
    oauth_status = models.CharField(
        max_length=20,
        choices=OAUTH_STATUS_CHOICES,
        default="",
        help_text="Verbindingsstatus aan onze kant.",
    )
    oauth_last_error = models.TextField(blank=True, default="")
    oauth_last_sync_at = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(
        default=False,
        help_text="Koppeling actief (bakker heeft verbonden).",
    )
    sync_products = models.BooleanField(
        default=True,
        help_text="Producten automatisch naar de kassa sturen.",
    )
    default_outlet_id = models.CharField(
        max_length=120,
        blank=True,
        default="",
        help_text="Gekozen standaard-outlet (zichtbaar in de kaart; nodig voor fase 2).",
    )
    tax_mode = models.CharField(
        max_length=20,
        choices=TAX_MODE_CHOICES,
        default="",
        help_text="Pricing-model van de store, gedetecteerd bij koppelen.",
    )
    tax_rate_mapping = models.JSONField(
        default=dict,
        blank=True,
        help_text="Cache: VatCategory-id (str) -> Lightspeed tax_id.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Lightspeed-koppeling"
        verbose_name_plural = "Lightspeed-koppelingen"

    def __str__(self) -> str:
        return f"{self.tenant.name} - Lightspeed ({'actief' if self.is_active else 'inactief'})"

    def get_secret(self, key: str) -> str:
        """Lees een versleuteld secret uit ``oauth_credentials`` (fail-closed: ontbreekt = "")."""
        return get_secret(self.oauth_credentials, key)

    def set_secret(self, key: str, value: str) -> None:
        """Schrijf een secret versleuteld in ``oauth_credentials`` (mutatie, daarna ``save()``)."""
        set_secret(self.oauth_credentials, key, value)


class LightspeedProductLink(models.Model):
    """Koppeling MadeFlow-product <-> Lightspeed-product, voor idempotentie en update."""

    objects = TenantQuerySet.as_manager()

    SYNC_STATUS_CHOICES = [
        ("pending", "Wacht"),
        ("synced", "Gesynct"),
        ("failed", "Mislukt"),
    ]

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="lightspeed_product_links",
    )
    product = models.OneToOneField(
        "products.Product",
        on_delete=models.CASCADE,
        related_name="lightspeed_link",
    )
    lightspeed_product_id = models.CharField(max_length=120, blank=True, default="", db_index=True)
    sync_status = models.CharField(max_length=20, choices=SYNC_STATUS_CHOICES, default="pending")
    error_message = models.TextField(blank=True, default="")
    last_pushed_hash = models.CharField(
        max_length=64,
        blank=True,
        default="",
        help_text="Hash van de laatst gepushte payload; gelijk = no-op-skip.",
    )
    synced_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Lightspeed-productkoppeling"
        verbose_name_plural = "Lightspeed-productkoppelingen"

    def __str__(self) -> str:
        return f"Lightspeed-link {self.pk} -> {self.lightspeed_product_id or '(nog niet gesynct)'}"


class LightspeedSyncLog(models.Model):
    """Audit-regel per sync-poging naar Lightspeed."""

    objects = TenantQuerySet.as_manager()

    STATUS_CHOICES = [
        ("pending", "Wacht"),
        ("synced", "Gesynct"),
        ("failed", "Mislukt"),
    ]

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="lightspeed_sync_logs",
    )
    record_id = models.CharField(max_length=120, help_text="MadeFlow product-id (later order-id).")
    lightspeed_id = models.CharField(max_length=120, blank=True, default="")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending")
    error_message = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "Lightspeed-synclog"
        verbose_name_plural = "Lightspeed-synclogs"

    def __str__(self) -> str:
        return f"{self.record_id} ({self.status})"

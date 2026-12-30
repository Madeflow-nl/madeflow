"""GoogleBusinessConfig: Google Business Profile-koppeling per tenant.

OneToOne naar Tenant, blauwdruk ``orders.models.accounting.AccountingConfig``.
OAuth-tokens worden Fernet-versleuteld in ``credentials`` opgeslagen via de
gedeelde helpers ``set_secret``/``get_secret`` (orders.services.accounting_credentials,
``enc::``-prefix); geen los EncryptedCharField. Zie
docs/features/google-business-profile-sync.md.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db import models

from core.managers import TenantQuerySet

if TYPE_CHECKING:
    from core.models import Tenant  # noqa: F401


class GoogleBusinessConfig(models.Model):
    """Google Business Profile-koppeling configuratie per tenant.

    OneToOne naar Tenant zodat de koppeling gescheiden blijft van het Tenant-model.
    Sync is eenrichting (MadeFlow -> Google) en draait alleen als ``is_active``.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.OneToOneField(
        "core.Tenant",
        on_delete=models.PROTECT,
        related_name="google_business_config",
    )
    credentials = models.JSONField(
        default=dict,
        blank=True,
        help_text=(
            "OAuth-tokens en Google-locatiecache. Secrets (access_token/refresh_token) "
            "zijn Fernet-versleuteld via orders.services.accounting_credentials "
            "(enc::-prefix); niet-secrets (expires_at, account_name, per-locatie "
            "snapshot/hash voor diff-bewuste sync) plat."
        ),
    )
    is_active = models.BooleanField(
        default=False,
        help_text="Bakker heeft de Google-sync aanstaan.",
    )
    last_sync_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "core"
        verbose_name = "Google Business Config"
        verbose_name_plural = "Google Business Configs"

    def __str__(self) -> str:
        status = "actief" if self.is_active else "inactief"
        return f"{self.tenant.name} - Google Business ({status})"

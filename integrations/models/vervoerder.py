"""Vervoerder-koppeling en zendingen per tenant (docs/features/verzendkoppeling.md).

``VervoerderKoppeling``: de API-key en het webhook-token versleuteld (``enc::``,
niet queryable). ``publiek_id`` staat in de webhook-URL, zodat de lookup nooit op
het versleutelde token hoeft. ``Zending``: één heen-zending per order (database-
constraint), een label-PDF met onraadbare naam (media is zonder auth).
"""

from __future__ import annotations

import secrets
import uuid
from typing import Any

from django.db import models
from django.db.models import Q

from core.managers import TenantQuerySet
from core.model_fields import EncryptedCharField
from core.storage import tenant_upload_path_yearly
from integrations.vervoerders.base import AANGEVRAAGD, STATUS_KEUZES


def _nieuw_webhook_token() -> str:
    return secrets.token_urlsafe(32)


class VervoerderKoppeling(models.Model):
    """Koppeling van één tenant met één vervoerder (provider)."""

    objects = TenantQuerySet.as_manager()

    PROVIDER_KEUZES = [("nep", "Test-vervoerder"), ("myparcel", "MyParcel")]

    tenant = models.ForeignKey(
        "core.Tenant", on_delete=models.PROTECT, related_name="vervoerder_koppelingen"
    )
    provider = models.CharField(max_length=20, choices=PROVIDER_KEUZES)
    api_key = EncryptedCharField(max_length=500, blank=True, default="")
    webhook_token = EncryptedCharField(max_length=500, default=_nieuw_webhook_token)
    publiek_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    is_active = models.BooleanField(default=True)
    laatst_getest_at = models.DateTimeField(null=True, blank=True)
    laatste_fout = models.CharField(max_length=500, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "provider"], name="uniq_vervoerder_koppeling_per_provider"
            ),
        ]

    def __str__(self) -> str:
        # Nooit de API-key of het token: alleen wie en welke vervoerder.
        return f"{self.get_provider_display()} ({self.tenant_id})"


class Zending(models.Model):
    """Een pakket heen of retour, met label en volgstatus."""

    objects = TenantQuerySet.as_manager()

    RICHTING_KEUZES = [("heen", "Heen"), ("retour", "Retour")]
    SOORT_KEUZES = [("pakket", "Pakket"), ("brievenbuspakje", "Brievenbuspakje")]

    tenant = models.ForeignKey("core.Tenant", on_delete=models.PROTECT, related_name="zendingen")
    order = models.ForeignKey("orders.Order", on_delete=models.PROTECT, related_name="zendingen")
    koppeling = models.ForeignKey(
        VervoerderKoppeling, on_delete=models.PROTECT, related_name="zendingen"
    )
    richting = models.CharField(max_length=10, choices=RICHTING_KEUZES, default="heen")
    soort = models.CharField(max_length=20, choices=SOORT_KEUZES)
    referentie = models.CharField(max_length=64)
    extern_id = models.CharField(max_length=64, blank=True, default="")
    # Aantal pakketten bij de vervoerder (multi collo), vastgelegd bij het aanmaken; het label
    # vraagt precies zoveel pagina's, ook als de order daarna nog wijzigt.
    colli = models.PositiveSmallIntegerField(default=1)
    barcode = models.CharField(max_length=64, blank=True, default="")
    status = models.CharField(max_length=20, choices=STATUS_KEUZES, default=AANGEVRAAGD)
    label_pdf = models.FileField(
        upload_to=tenant_upload_path_yearly("labels/pdf/"), blank=True, null=True
    )
    # True = het label is bij het ophalen al opgemaakt (eigen blok, eventueel tak): labels van
    # vóór het huisstijllabel. Die komen op A5 zonder tweede blok of versiering.
    opgemaakt = models.BooleanField(default=False)
    track_url = models.URLField(blank=True, default="")
    fout_melding = models.CharField(max_length=500, blank=True, default="")
    laatste_status_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["order"], condition=Q(richting="heen"), name="uniq_heen_zending_per_order"
            ),
            models.UniqueConstraint(
                fields=["koppeling", "extern_id"],
                condition=~Q(extern_id=""),
                name="uniq_zending_extern_id_per_koppeling",
            ),
        ]
        indexes = [models.Index(fields=["tenant", "status"])]

    def __str__(self) -> str:
        return f"Zending {self.referentie} ({self.status})"

    @staticmethod
    def soort_voor(order: Any) -> str:
        """Soort zending uit ``Order.shipping_method``; leeg (oude orders) = pakket."""
        return order.shipping_method or "pakket"

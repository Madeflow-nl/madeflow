"""Bio-certificaten van leveranciers en van de eigen bakkerij (docs/features/winkelpaginas.md).

Los van ``sourcing/models.py`` (bestandsbudget); daar onderaan geimporteerd zodat Django
het model vindt. De regel of een bio-claim mag, staat in ``sourcing/services/bio_claim.py``.
"""

from __future__ import annotations

from datetime import date
from urllib.parse import urlsplit

from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext

from core.managers import TenantQuerySet

TRACES_HOST = "webgate.ec.europa.eu"


def traces_url_fout(url: str) -> str | None:
    """Foutmelding als de link niet naar het EU-bioregister TRACES wijst, anders None."""
    if not url:
        return None
    delen = urlsplit(url)
    if delen.scheme != "https" or delen.hostname != TRACES_HOST:
        return gettext("Alleen een https-link naar %(host)s (TRACES, het EU-bioregister).") % {
            "host": TRACES_HOST
        }
    return None


class BioCertificaat(models.Model):
    """Een bio-certificaat; zonder leverancier is het dat van de bakkerij zelf."""

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant", on_delete=models.CASCADE, related_name="bio_certificaten"
    )
    supplier = models.ForeignKey(
        "sourcing.Supplier",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="bio_certificaten",
        help_text="Leeg = het certificaat van de eigen bakkerij.",
    )
    nummer = models.CharField(
        max_length=80, help_text="Bijvoorbeeld NL-BIO-01.528-0001910.2026.002"
    )
    controleorgaan = models.CharField(max_length=120, default="Skal Biocontrole")
    geldig_van = models.DateField()
    geldig_tot = models.DateField()
    traces_url = models.URLField(blank=True, default="", max_length=300)
    producten = models.TextField(
        blank=True, default="", help_text="Wat het certificaat dekt, zoals op het certificaat."
    )
    laatste_inspectie = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "sourcing"
        ordering = ["supplier__name", "-geldig_tot"]
        indexes = [models.Index(fields=["tenant", "geldig_tot"])]
        constraints = [
            models.UniqueConstraint(fields=["tenant", "nummer"], name="uniq_biocertificaat_nummer"),
            models.CheckConstraint(
                condition=models.Q(geldig_tot__gte=models.F("geldig_van")),
                name="biocertificaat_tot_na_van",
            ),
        ]

    def __str__(self) -> str:
        return self.nummer

    def is_geldig_op(self, dag: date) -> bool:
        return self.geldig_van <= dag <= self.geldig_tot

    def clean(self) -> None:
        super().clean()
        fouten: dict[str, str] = {}
        if self.geldig_van and self.geldig_tot and self.geldig_tot < self.geldig_van:
            fouten["geldig_tot"] = gettext("De einddatum ligt voor de begindatum.")
        fout = traces_url_fout(self.traces_url)
        if fout:
            fouten["traces_url"] = fout
        if self.supplier is not None and self.supplier.tenant_id != self.tenant_id:
            fouten["supplier"] = gettext("Deze leverancier hoort niet bij deze bakkerij.")
        if fouten:
            raise ValidationError(fouten)

"""Huisstijllabel per tenant (docs/features/verzendkoppeling.md, PLAN_HUISSTIJLLABEL).

Standaard print een bakkerij het gewone label van de vervoerder. Zet ze ``aan``, dan komt elk
label midden op een A5-vel met het eigen blok en een zelf geüploade ``versiering`` (PNG, staand
A5). Los van ``VervoerderKoppeling``: loskoppelen wist die koppeling, deze instelling blijft.
``voorbeeld`` is de bij het opslaan gerenderde preview voor de instellingenkaart.
"""

from __future__ import annotations

from typing import Any

from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext_lazy as _

from core.managers import TenantQuerySet
from core.storage import tenant_upload_path

PNG_HANDTEKENING = b"\x89PNG\r\n\x1a\n"


def is_png(bestand: Any) -> bool:
    """Kijkt naar de eerste bytes, niet naar de extensie; zet de leespositie terug."""
    if not bestand:
        return False
    try:
        positie = bestand.tell()
    except (AttributeError, OSError, ValueError):
        positie = 0
    try:
        bestand.seek(0)
        kop = bestand.read(len(PNG_HANDTEKENING))
    except (AttributeError, OSError, ValueError):
        return False
    finally:
        try:
            bestand.seek(positie)
        except (AttributeError, OSError, ValueError):
            pass
    return bool(kop == PNG_HANDTEKENING)


class LabelHuisstijl(models.Model):
    """Of een tenant het huisstijllabel gebruikt, en met welke versiering."""

    objects = TenantQuerySet.as_manager()

    tenant = models.OneToOneField(
        "core.Tenant", on_delete=models.CASCADE, related_name="label_huisstijl"
    )
    aan = models.BooleanField(default=False)
    versiering = models.ImageField(
        upload_to=tenant_upload_path("labels/huisstijl/"), blank=True, default=""
    )
    voorbeeld = models.ImageField(
        upload_to=tenant_upload_path("labels/huisstijl/"), blank=True, default=""
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"Huisstijllabel ({self.tenant_id}, {'aan' if self.aan else 'uit'})"

    def clean(self) -> None:
        super().clean()
        if self.versiering and not is_png(self.versiering):
            raise ValidationError({"versiering": _("Dit is geen PNG.")})

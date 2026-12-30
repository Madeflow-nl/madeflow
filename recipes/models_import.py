"""Staging-model voor de AI-recepten-import (intern onboarding-tool).

``RecipeImport`` houdt het geparste resultaat (JSON) vast tussen uploaden en
bevestigen, plus het bronbestand (onraadbare filename, want media wordt zonder
auth geserveerd) en de audit-velden voor de 90-dagen-retentie.

Bewust in een eigen module en niet in ``recipes/models.py``: dat bestand staat al
rond de 400 regels (de bestandsomvang-guidance, ADR-0007). Het model registreert
zich onder de recipes-app via ``app_label`` + een re-export-import boven in
``recipes/models.py`` (zelfde mechaniek als de ``products/models``-package).
"""

from __future__ import annotations

import os
import uuid

from django.conf import settings
from django.db import models

from core.managers import TenantQuerySet
from core.validators import validate_recipe_upload


def recipe_import_upload_to(instance: RecipeImport, filename: str) -> str:
    """Bouw een onraadbaar, tenant-gescopt pad voor het bronbestand.

    Resultaat: ``tenants/{pk}/recipe_imports/{uuid}{ext}``. Media wordt zonder
    auth geserveerd, dus de originele (raadbare) naam mag nooit het pad bepalen;
    de echte naam bewaren we los in ``source_filename`` voor weergave.
    """
    ext = os.path.splitext(filename)[1].lower()
    tenant_id = getattr(instance, "tenant_id", None)
    tid = str(tenant_id) if tenant_id is not None else "shared"
    return os.path.join("tenants", tid, "recipe_imports", f"{uuid.uuid4().hex}{ext}")


class RecipeImportKind(models.TextChoices):
    """Soort bronbestand dat de bakker aanlevert."""

    EXCEL = "excel", "Excel"
    FOTO = "foto", "Foto"
    PDF = "pdf", "PDF"


class RecipeImportStatus(models.TextChoices):
    """Levensloop van een import, van upload tot bevestigd recept."""

    UPLOADED = "uploaded", "Geüpload"
    PARSING = "parsing", "Bezig met lezen"
    REVIEW = "review", "Te controleren"
    CONFIRMED = "confirmed", "Bevestigd"
    ERROR = "error", "Fout"


class RecipeImport(models.Model):
    """Eén geupload bakkers-receptenbestand in afwachting van controle.

    Tenant-gescopt op de DOEL-tenant (in welke bakker de recepten landen), niet
    op wie uploadt. De zware services (ingest/parse/match/confirm) lezen en
    schrijven ``raw_parse``; pas bij ``confirm`` ontstaan echte ``Recipe``-records.
    """

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="recipe_imports",
        help_text="Doel-tenant waarin de recepten landen.",
    )
    source_filename = models.CharField(
        max_length=255,
        help_text="Originele bestandsnaam, voor weergave in de review.",
    )
    source_file = models.FileField(
        upload_to=recipe_import_upload_to,
        validators=[validate_recipe_upload],
        help_text="Het geuploade bronbestand met onraadbare opslagnaam.",
    )
    kind = models.CharField(max_length=10, choices=RecipeImportKind.choices)
    status = models.CharField(
        max_length=10,
        choices=RecipeImportStatus.choices,
        default=RecipeImportStatus.UPLOADED,
    )
    raw_parse = models.JSONField(
        default=dict,
        blank=True,
        help_text="Geparst resultaat met confidence/source_text/sanity-checks.",
    )
    error_message = models.TextField(
        blank=True,
        default="",
        help_text="Toelichting bij status=error.",
    )
    correction_count = models.PositiveIntegerField(
        default=0,
        help_text="Aantal veld-correcties dat de mens deed (parse-kwaliteit, noord-ster).",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="recipe_imports",
        help_text="Superuser die de import startte; blijft leeg bij verwijderde user.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        app_label = "recipes"
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["tenant", "status"])]

    def __str__(self) -> str:
        return f"{self.source_filename} ({self.get_status_display()})"

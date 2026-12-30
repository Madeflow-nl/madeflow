"""Receptversies en proeven (ADR-0023, PLAN_RECEPT_VERSIES fase B).

De live tabellen (Recipe, RecipeIngredient, RecipeComposition, PreparationStep) zijn altijd de
versie in gebruik. Een ``RecipeVersion`` bewaart een snapshot: van de versie in gebruik, van
eerdere versies, en van proeven die nog niet live zijn. Zie docs/features/recept-versies.md.
"""

from __future__ import annotations

from django.conf import settings
from django.db import models

from core.managers import TenantQuerySet
from core.models import Tenant


class RecipeVersionStatus:
    PROEF = "proef"
    GEPLAND = "gepland"
    IN_GEBRUIK = "in_gebruik"
    EERDER = "eerder"
    WEGGEGOOID = "weggegooid"

    CHOICES = [
        (PROEF, "Proef"),
        (GEPLAND, "Gepland"),
        (IN_GEBRUIK, "In gebruik"),
        (EERDER, "Eerder"),
        (WEGGEGOOID, "Weggegooid"),
    ]


class RecipeVersion(models.Model):
    """Eén versie of proef van een recept, met een complete snapshot (formaat 1)."""

    objects = TenantQuerySet.as_manager()

    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="recipe_versions")
    recipe = models.ForeignKey("recipes.Recipe", on_delete=models.CASCADE, related_name="versions")
    nummer = models.PositiveIntegerField(help_text="Oplopend per recept: v1, v2, ...")
    status = models.CharField(max_length=12, choices=RecipeVersionStatus.CHOICES)
    naam = models.CharField(max_length=80, blank=True, default="", help_text="Naam van een proef.")
    basis = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="afgeleid",
        help_text="De versie waar deze proef op is gebaseerd.",
    )
    snapshot = models.JSONField(default=dict)
    # g of kg in deze proef (eindproef 9 dec 2026, de productowner "1a"): een klik in een proef geldt alleen
    # voor die proef en gaat bij in gebruik nemen naar het recept (``recept_eenheid``). Zelfde vorm
    # als ``Recipe.eenheden``; de regels op de sleutel van het proefdetail (ook negatief).
    eenheden = models.JSONField(
        default=dict,
        db_default=models.Value({}, output_field=models.JSONField()),
        blank=True,
        help_text="Invoereenheid g/kg in deze proef (alleen weergave).",
    )
    wijzigingen = models.JSONField(
        default=list, help_text="Verschillen met de basis, voor de versielijst (gestructureerd)."
    )
    gepland_tegen = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text="De versie in gebruik op het moment van plannen. Is op de ingangsdatum een "
        "andere stand live, dan gaat de geplande versie niet vanzelf in gebruik.",
    )
    # Gedeeld subrecept (B7): een kindproef hoort bij de proef van een hoofdrecept en gaat met
    # die proef in gebruik. "alle" = het subrecept zelf wijzigt (alle recepten die het gebruiken),
    # "eigen" = bij in gebruik nemen komt er een kopie van het subrecept, alleen voor dit recept.
    hoort_bij = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="kindproeven",
    )
    subrecept_keuze = models.CharField(
        max_length=8, blank=True, default="", choices=[("alle", "alle"), ("eigen", "eigen")]
    )
    tussenstanden = models.JSONField(
        default=list,
        help_text="Eerdere opslagen van een proef (nieuwste laatst, max 20): niets gaat verloren.",
    )
    ingangsdatum = models.DateField(null=True, blank=True)
    in_gebruik_van = models.DateTimeField(null=True, blank=True)
    in_gebruik_tot = models.DateTimeField(null=True, blank=True)
    gemaakt_door = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True
    )
    aangemaakt = models.DateTimeField(auto_now_add=True)
    bijgewerkt = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["recipe", "-nummer"]
        constraints = [
            models.UniqueConstraint(fields=["recipe", "nummer"], name="receptversie_nummer_uniek"),
        ]
        indexes = [models.Index(fields=["recipe", "status"])]

    def __str__(self) -> str:
        return f"{self.recipe_id} v{self.nummer} ({self.status})"

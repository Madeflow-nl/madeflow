"""Velden voor het websiteontwerp op de huisstijl (PLAN_DEMO_MAKERS, stap 1).

Los van ``brandkit.py`` gehouden, net als het keurmerk: het ontwerp is een eigen onderwerp
en de huisstijl zit al tegen haar regelbudget aan.
"""

from __future__ import annotations

from django.db import models
from django.utils.translation import gettext_lazy as _

ONTWERP_KLASSIEK = "klassiek"
ONTWERP_ATELIER = "atelier"


# Keuzekaartjes bij Instellingen > Uitstraling: (waarde, naam, korte omschrijving).
ONTWERP_KAARTJES = (
    (ONTWERP_KLASSIEK, _("Klassiek"), _("Rustig, met blokken onder elkaar")),
    (ONTWERP_ATELIER, _("Atelier"), _("Groot beeld, een verhaal en de kaart")),
)


class OntwerpVelden(models.Model):
    """Welk ontwerp de homepage krijgt, en de teksten die alleen dat ontwerp gebruikt."""

    website_ontwerp = models.CharField(
        max_length=20,
        choices=[
            (ONTWERP_KLASSIEK, "Klassiek"),
            (ONTWERP_ATELIER, "Atelier"),
        ],
        default=ONTWERP_KLASSIEK,
        help_text=(
            "Ontwerp van de homepage. Atelier werkt alleen met het website-thema aan; "
            "zonder thema blijft de gewone webshop-homepage staan."
        ),
    )
    ontwerp_teksten = models.JSONField(
        default=dict,
        blank=True,
        help_text=(
            "Teksten voor het ontwerp (held, stelling, kaart, tijdlijn, bestellen). "
            "Leeg = het ontwerp valt terug op slogan, over-ons en de bakkerijnaam. "
            "Zie docs/features/website-ontwerp-atelier.md voor de sleutels."
        ),
    )

    class Meta:
        abstract = True

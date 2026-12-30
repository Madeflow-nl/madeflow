"""Kaart "Verzendsoorten" op de bestelproces-tab (docs/features/verzenden-per-post.md).

Los van ``BestelprocessForm`` (partial save): een ongeldige pakketprijs blokkeert
de overige instellingen niet. Bedragen incl btw zoals de bakker ze intikt.
"""

from __future__ import annotations

from typing import Any

from django import forms
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from core.forms import BedragField, TenantForm

MAX_GRAM_MIN = 100
MAX_GRAM_MAX = 30000
# Maximaal gewicht per pakket: PostNL neemt tot 31,5 kg; onder 1 kg is geen pakket.
PAKKET_MAX_GRAM_MIN = 1000
PAKKET_MAX_GRAM_MAX = 31500


class VerzendsoortenForm(TenantForm):
    # Verborgen marker: alleen als de kaart meeging, telt een uit-gezet vinkje als "uit".
    verzendsoorten_kaart = forms.BooleanField(required=False)
    pakket_prijs = BedragField(
        required=False,
        min_value=0,
        max_value=999,
        error_messages={"invalid": gettext_lazy("Ongeldige prijs voor een pakket")},
    )
    brievenbuspakje_aan = forms.BooleanField(required=False)
    brievenbus_prijs = BedragField(
        required=False,
        min_value=0,
        max_value=999,
        error_messages={"invalid": gettext_lazy("Ongeldige prijs voor een brievenbuspakje")},
    )
    brievenbus_max_gram = forms.IntegerField(
        required=False, min_value=MAX_GRAM_MIN, max_value=MAX_GRAM_MAX
    )
    # Leeg = één pakket per bestelling (verzendkosten niet op gewicht).
    pakket_max_gram = forms.IntegerField(
        required=False,
        min_value=PAKKET_MAX_GRAM_MIN,
        max_value=PAKKET_MAX_GRAM_MAX,
        error_messages={
            "min_value": gettext_lazy("Maximaal gewicht per pakket moet minstens 1000 gram zijn."),
            "max_value": gettext_lazy("Maximaal gewicht per pakket mag hooguit 31500 gram zijn."),
        },
    )

    def clean(self) -> dict[str, Any]:
        cleaned: dict[str, Any] = super().clean() or {}
        if cleaned.get("brievenbuspakje_aan") and cleaned.get("brievenbus_prijs") is None:
            self.add_error("brievenbus_prijs", _("Vul een prijs in voor het brievenbuspakje."))
        return cleaned

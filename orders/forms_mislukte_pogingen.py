"""Periode-filter voor de lijst Mislukte bestelpogingen (``orders/views/mislukte_pogingen.py``).

Ongeldige of lege waarde valt stil terug op "Deze week", net als de tab-filters elders:
een verkeerde link toont dan gewoon de lijst in plaats van een foutpagina (ADR-0002).
"""

from __future__ import annotations

from django import forms

from core.forms import TenantForm
from orders.services.mislukte_pogingen import PERIODE_WEEK, PERIODES


class MisluktePogingenFilterForm(TenantForm):
    """``periode``: vandaag, week of alles."""

    periode = forms.CharField(required=False, max_length=10)

    def clean_periode(self) -> str:
        raw = (self.cleaned_data.get("periode") or "").strip()
        return raw if raw in PERIODES else PERIODE_WEEK

    def gekozen_periode(self) -> str:
        """De schone periode; ``week`` als de form ongeldig is."""
        return self.cleaned_data["periode"] if self.is_valid() else PERIODE_WEEK

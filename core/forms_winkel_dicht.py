"""Kaart "Winkel nog dicht" in de instellingen (docs/features/winkel-dicht.md)."""

from __future__ import annotations

from django import forms
from django.utils.translation import gettext_lazy

ACTIES = [
    ("dicht", "Zet de winkel dicht"),
    ("open", "Zet de winkel open"),
    ("nieuwe_link", "Maak een nieuwe voorbeeldlink"),
]


class WinkelDichtForm(forms.Form):
    actie = forms.ChoiceField(
        choices=ACTIES, error_messages={"invalid_choice": gettext_lazy("Onbekende actie.")}
    )

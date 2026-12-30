"""Expliciete bevestiging voor het verwijderen van een bestelling."""

from __future__ import annotations

from django import forms


class BestellingVerwijderForm(forms.Form):
    bevestigd = forms.BooleanField(required=True)

"""
Forms for the recipes app.
"""

from __future__ import annotations

from django import forms


class ReceptZoekForm(forms.Form):
    """Zoekparameters van de receptzoeker (``?id=`` zoekt precies één recept)."""

    id = forms.IntegerField(required=False, min_value=1)


class GewichtKeuzeVraagForm(forms.Form):
    """Wat het productformulier nu heeft staan, voor de vraag tussen batch- en productgewicht.

    ``product`` leeg = een nieuw product; ``gewicht`` en ``stuks`` leeg = niet ingevuld.
    """

    product = forms.IntegerField(required=False, min_value=1)
    gewicht = forms.IntegerField(required=False, min_value=1)
    stuks = forms.IntegerField(required=False, min_value=1)

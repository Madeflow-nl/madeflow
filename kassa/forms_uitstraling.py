"""Formulier voor de uitstraling van de kassa (PLAN_KEUZELIJSTEN K5a).

Alleen invoercontrole; opslaan en loggen doet ``kassa.services.uitstraling``. De kleur is een
keuze uit vaste sets, dus een vrije hex of script komt er nooit door.
"""

from __future__ import annotations

from django import forms

from kassa.models import KassaSettings


class UitstralingForm(forms.Form):
    kleurset = forms.ChoiceField(choices=KassaSettings.KLEURSET_CHOICES)
    logo_tonen = forms.BooleanField(required=False)
    tegels = forms.ChoiceField(choices=KassaSettings.TEGELS_CHOICES)

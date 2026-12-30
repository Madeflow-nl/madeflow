"""Buitendeur voor het afhandelen van een niet bevestigde pinbetaling (CCV_9d).

De dienst (``payments.services_pin_unconfirmed``) toetst rol, bakkerij en toestand nog een keer.
"""

from __future__ import annotations

from django import forms

from core.forms import TenantForm

ACTIE_BINNEN = "binnen"
ACTIE_AFSCHRIJVEN = "afschrijven"


class PinNietBevestigdForm(TenantForm):
    """De keuze van de eigenaar, met de bevestigingsstap als verplicht vinkje."""

    actie = forms.ChoiceField(
        choices=((ACTIE_BINNEN, "binnen"), (ACTIE_AFSCHRIJVEN, "afschrijven"))
    )
    # Alleen het bevestigingspaneel onder de rij stuurt dit mee: zonder geen afhandeling.
    bevestigd = forms.BooleanField(required=True)

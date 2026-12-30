"""Buitendeur voor "Herroeping verwerken" op de orderdetail (docs/features/herroeping.md).

Alleen de actie komt van de client; welke herroeping het is, volgt uit de URL en de tenant.
Annuleren mag alleen bij een hele bestelling die nog niet verzonden is (de service toetst
hetzelfde fail-closed).
"""

from __future__ import annotations

from typing import Any

from django import forms

from orders.models import Herroeping
from orders.services.herroeping_verwerken import ACTIE_ANNULEREN, ACTIE_VERWERKT, kan_annuleren


class HerroepingVerwerkenForm(forms.Form):
    actie = forms.ChoiceField(
        choices=[
            (ACTIE_ANNULEREN, "Niet versturen en terugbetalen"),
            (ACTIE_VERWERKT, "Verwerkt"),
        ]
    )

    def __init__(self, *args: Any, herroeping: Herroeping, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.herroeping = herroeping

    def clean(self) -> dict[str, Any]:
        data: dict[str, Any] = super().clean() or {}
        if data.get("actie") == ACTIE_ANNULEREN and not kan_annuleren(self.herroeping):
            raise forms.ValidationError(
                "Alleen een hele bestelling die nog niet verzonden is kun je hier annuleren."
            )
        return data

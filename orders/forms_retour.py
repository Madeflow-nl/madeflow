"""Buitendeur voor "Retour ontvangen" op de orderdetail (docs/features/retour.md).

De regelset komt van de server (de retour), nooit van de client: per retourregel een
ontvangen aantal (0 t/m aangemeld) en een vinkje "terug in de verkoop".
"""

from __future__ import annotations

from typing import Any

from django import forms

from orders.models import Retour


class RetourOntvangenForm(forms.Form):
    def __init__(self, *args: Any, retour: Retour, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.retour = retour
        self.regels = list(retour.regels.select_related("orderregel__product"))
        for regel in self.regels:
            self.fields[f"ontvangen_{regel.pk}"] = forms.IntegerField(
                min_value=0, max_value=regel.aantal, initial=regel.aantal
            )
            self.fields[f"terug_{regel.pk}"] = forms.BooleanField(required=False)

    def regel_waarden(self) -> list[tuple[int, int, bool]]:
        """(retourregel-id, ontvangen, terug in de verkoop) per regel, na ``is_valid``."""
        return [
            (
                regel.pk,
                int(self.cleaned_data[f"ontvangen_{regel.pk}"]),
                bool(self.cleaned_data[f"terug_{regel.pk}"]),
            )
            for regel in self.regels
        ]


class RetourCodeForm(forms.Form):
    """Gratis retour sturen: het bericht van de bakker (platte tekst, in de mail escaped)."""

    bericht = forms.CharField(max_length=1000, strip=True, widget=forms.Textarea)

from __future__ import annotations

from typing import Any

from django import forms


class ForecastQueryForm(forms.Form):
    """Valideert de datum-filter-queryparams van het forecast-endpoint.

    Beide velden zijn optioneel; leeg = geen ondergrens/bovengrens. De view bindt
    dit aan ``request.GET`` in plaats van de raw params zelf te lezen (CLAUDE.md).
    """

    date_from = forms.DateField(required=False)
    date_to = forms.DateField(required=False)

    def clean(self) -> dict[str, Any]:
        cleaned: dict[str, Any] = super().clean() or {}
        van = cleaned.get("date_from")
        tot = cleaned.get("date_to")
        if van and tot and van > tot:
            raise forms.ValidationError("date_from mag niet na date_to liggen.")
        return cleaned

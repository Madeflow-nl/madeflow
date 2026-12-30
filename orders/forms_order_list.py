"""Aanvullende lijstparameters; gedeelde datum/statusfilters houden hun bestaande pad."""

from __future__ import annotations

from typing import Any

from django import forms


class _ListIntegerField(forms.Field):
    def to_python(self, value: Any) -> int | None:
        # IntegerField accepteert ook "1.0"; het bestaande API-contract doet dat niet.
        try:
            return int(value)
        except (ValueError, TypeError):
            return None


class _ListSearchField(forms.Field):
    def to_python(self, value: Any) -> str:
        # Alleen strippen: geen extra validatie of gewijzigde zoektekst bij extractie.
        return "" if value is None else str(value).strip()


class OrderListParametersForm(forms.Form):
    """Lees geldige velden afzonderlijk: een onbekende keuze beïnvloedt de rest niet.

    De oorspronkelijke QueryDict blijft beschikbaar voor gedeelde filters en
    sleutel-aanwezigheid. Deze Form verandert geen historische foutresponsen.
    """

    filter = forms.ChoiceField(
        required=False,
        choices=[
            (value, value)
            for value in (
                "action_required",
                "cod_ready_overdue",
                "per_post",
                "vandaag_afhalen",
                "geschiedenis",
            )
        ],
    )
    tab = forms.ChoiceField(required=False, choices=[("new", "new"), ("remarks", "remarks")])
    search = _ListSearchField(required=False)
    limit = _ListIntegerField(required=False)
    offset = _ListIntegerField(required=False)

    def clean_limit(self) -> int:
        value = self.cleaned_data["limit"]
        return min(200 if value is None else int(value), 200)

    def clean_offset(self) -> int:
        value = self.cleaned_data["offset"]
        return max(0 if value is None else int(value), 0)

    @property
    def mark_seen(self) -> bool:
        return "mark_seen" in self.data

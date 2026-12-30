"""Matrixperiode met de bestaande defaults en onafhankelijke dagselectie."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from django import forms

from production.forms import MatrixDagForm


class _MatrixISODateField(forms.Field):
    def to_python(self, value: Any) -> date | None:
        if value in self.empty_values:
            return None
        try:
            return date.fromisoformat(value)
        except (TypeError, ValueError) as exc:
            raise forms.ValidationError("Ongeldige datum.") from exc


class MatrixPeriodForm(MatrixDagForm):
    """Behoud per veld geldige invoer en herstel ongeldige periodes in cleaned_data.

    De view toont ook bij veldfouten het historisch gekozen bereik. De meegegeven
    dag houdt de klokgrens expliciet en verandert de PDF-views niet.
    """

    period = forms.ChoiceField(
        required=False, choices=[(p, p) for p in ("week", "today", "tomorrow", "custom")]
    )
    start_date = _MatrixISODateField(required=False)
    end_date = _MatrixISODateField(required=False)

    def __init__(self, *args: Any, today: date, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.today = today

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        period = data.get("period") or "week"
        if period == "custom":
            start, end = data.get("start_date"), data.get("end_date")
            if start is None or end is None:
                period, start, end = "today", self.today, self.today
            elif start > end:
                start, end = end, start
        elif period in ("today", "tomorrow"):
            start = self.today + timedelta(days=1 if period == "tomorrow" else 0)
            end = start
        else:
            period = "week"
            start = self.today - timedelta(days=self.today.weekday())
            end = start + timedelta(days=6)
        day = data.get("dag")
        data.update(period=period, date_from=start, date_to=end)
        data["selected_day"] = day.isoformat() if day is not None and start <= day <= end else None
        return data

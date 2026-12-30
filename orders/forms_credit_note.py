"""Input voor creditfactuur aanmaken en terugbetaal-acties (ADR-0002, buitendeur).

Plain ``forms.Form`` (geen ``TenantForm``): geen tenant-gebonden keuzes; de view
haalt de factuur tenant-gescoped op en de service is het tweede vangnet
(``credit_note_service._validate_corrections``). De view parst de JSON-body en
geeft de dict als ``data`` mee, zoals bij de andere JSON-endpoints.
"""

from __future__ import annotations

from typing import Any

from django import forms

MAX_CORRECTIONS = 200
MAX_REASON_LENGTH = 500

CREDIT_REFUND_ACTION_REFUNDED = "terugbetaald"
CREDIT_REFUND_ACTION_RETRY = "opnieuw"


class CreditNoteCreateForm(forms.Form):
    """Correcties per factuurregel, reden en of de creditmail direct mee moet.

    ``corrections`` is een lijst van ``{"line_index": int, "new_quantity": int}``.
    Hier alleen de vorm (gehele getallen, niet negatief, geen dubbele regel); of
    de aantallen kloppen met de factuur toetst de service.
    ``send_mail`` staat standaard aan: ontbreekt de sleutel, dan mailen we.
    """

    corrections = forms.JSONField()
    reason = forms.CharField(required=False, max_length=MAX_REASON_LENGTH, strip=True)
    send_mail = forms.BooleanField(required=False)

    def clean_corrections(self) -> list[dict[str, int]]:
        raw = self.cleaned_data.get("corrections")
        if not isinstance(raw, list) or not raw:
            raise forms.ValidationError("Geef minstens één correctie op.")
        if len(raw) > MAX_CORRECTIONS:
            raise forms.ValidationError("Te veel correcties in één keer.")
        cleaned: list[dict[str, int]] = []
        seen: set[int] = set()
        for item in raw:
            line_index = _non_negative_int(item, "line_index")
            new_quantity = _non_negative_int(item, "new_quantity")
            if line_index in seen:
                raise forms.ValidationError("Elke factuurregel mag maar één keer voorkomen.")
            seen.add(line_index)
            cleaned.append({"line_index": line_index, "new_quantity": new_quantity})
        return cleaned

    def clean_send_mail(self) -> bool:
        if "send_mail" not in self.data:
            return True
        return bool(self.cleaned_data.get("send_mail"))


class CreditRefundActionForm(forms.Form):
    """Actie op de terugbetaling van een creditfactuur.

    ``terugbetaald``: de bakker heeft het geld zelf overgemaakt ("Terugbetaald" of
    "Zelf overgemaakt"). ``opnieuw``: een mislukte Mollie-refund opnieuw proberen.
    """

    action = forms.ChoiceField(
        choices=[
            (CREDIT_REFUND_ACTION_REFUNDED, "Terugbetaald"),
            (CREDIT_REFUND_ACTION_RETRY, "Opnieuw proberen"),
        ]
    )


def _non_negative_int(item: Any, key: str) -> int:
    """Geheel getal >= 0 uit een correctie, anders een nette formfout."""
    if not isinstance(item, dict):
        raise forms.ValidationError("Een correctie moet een regel en een aantal hebben.")
    value = item.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise forms.ValidationError("Regel en aantal moeten hele getallen van 0 of meer zijn.")
    return value

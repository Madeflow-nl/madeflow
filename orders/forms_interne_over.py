"""Formulier: wat er van een interne bestelling over was, per product."""

from __future__ import annotations

from dataclasses import dataclass

from django import forms
from django.utils.translation import gettext_lazy as _


@dataclass(frozen=True)
class OverRegel:
    """Eén product van de interne bestelling: hoeveel er mee ging en hoeveel er al over staat."""

    product_id: int
    naam: str
    mee: int
    over: int

    @property
    def veld(self) -> str:
        return f"over_{self.product_id}"


class InterneOverForm(forms.Form):
    """Per product een aantal over: nooit negatief, nooit meer dan er mee ging.

    ``voorstel_houden`` aan: alleen derving, het voorstel voor volgende week blijft.
    """

    voorstel_houden = forms.BooleanField(
        required=False, label=_("Voorstel volgende week niet aanpassen")
    )

    def __init__(
        self,
        *args: object,
        regels: list[OverRegel],
        voorstel_houden: bool = False,
        **kwargs: object,
    ) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        self.regels = regels
        self.fields["voorstel_houden"].initial = voorstel_houden
        for regel in regels:
            self.fields[regel.veld] = forms.IntegerField(
                label=regel.naam,
                min_value=0,
                max_value=regel.mee,
                initial=regel.over,
                error_messages={
                    "max_value": _("Er kan niet meer over zijn dan er mee ging."),
                    "min_value": _("Over kan niet minder dan 0 zijn."),
                },
            )

    def aantallen(self) -> dict[int, int]:
        """Per product-id het aantal over (na ``is_valid``)."""
        return {r.product_id: self.cleaned_data[r.veld] for r in self.regels}

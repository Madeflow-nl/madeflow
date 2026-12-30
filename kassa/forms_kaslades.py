"""Formulieren voor het blok Kaslades in Instellingen > Kassa (PLAN_KASLADES COMMIT_3b)."""

from __future__ import annotations

from typing import Any

from django import forms
from django.utils.translation import gettext_lazy as _

from core.forms import TenantForm


class KasladeNieuwForm(TenantForm):
    naam = forms.CharField(max_length=60, label=_("Naam van de kassalade"))


class KasladeUitForm(TenantForm):
    la_id = forms.IntegerField()


class KasladeKoppelForm(TenantForm):
    """Per toestel en per afhaallocatie een la. Leeg = de standaardla.

    De velden ontstaan uit de toestellen en locaties van deze bakkerij (``toestel_<id>``,
    ``locatie_<id>``), dus een id van een andere bakkerij kan niet eens worden ingediend.
    """

    def __init__(
        self,
        *args: Any,
        toestellen: list[Any],
        locaties: list[Any],
        lades: list[Any],
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        keuzes = [("", _("Standaardkassalade"))] + [
            (str(la.pk), la.naam) for la in lades if not la.standaard
        ]
        for toestel in toestellen:
            self.fields[f"toestel_{toestel.pk}"] = forms.ChoiceField(choices=keuzes, required=False)
        for locatie in locaties:
            self.fields[f"locatie_{locatie.pk}"] = forms.ChoiceField(choices=keuzes, required=False)

    def _per(self, prefix: str) -> dict[int, int | None]:
        return {
            int(naam.removeprefix(prefix)): (int(waarde) if waarde else None)
            for naam, waarde in self.cleaned_data.items()
            if naam.startswith(prefix)
        }

    def toestellen(self) -> dict[int, int | None]:
        return self._per("toestel_")

    def locaties(self) -> dict[int, int | None]:
        return self._per("locatie_")

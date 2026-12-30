"""Formulieren voor het instellingenscherm Bonprinters (PLAN_BONPRINTERS C6).

Alleen invoercontrole; opslaan en loggen doet ``kassa.services.bonprinter_beheer``.
"""

from __future__ import annotations

from django import forms

from kassa.models import BonPrinter, KassaSettings
from kassa.services.bonprinter_beheer import PRINTER_VELDEN


class BonPrinterForm(forms.ModelForm):  # type: ignore[type-arg]
    """De velden van een printer. Uniek per bakkerij controleert de service (tenant is geen veld)."""

    class Meta:
        model = BonPrinter
        fields = list(PRINTER_VELDEN)


class SoortForm(forms.Form):
    naam = forms.CharField(max_length=40)
    volgorde = forms.IntegerField(min_value=0, max_value=999, required=False)


class RoutesForm(forms.Form):
    """Per soort (en voor de klantbon) de printers. Alleen id's die de view aanbiedt zijn geldig."""

    def __init__(
        self, *args: object, soort_ids: list[int], printer_ids: list[int], **kwargs: object
    ) -> None:
        super().__init__(*args, **kwargs)  # type: ignore[arg-type]
        self.sleutels = ["klantbon", *(str(s) for s in soort_ids)]
        for sleutel in self.sleutels:
            self.fields[f"route_{sleutel}"] = forms.TypedMultipleChoiceField(
                choices=[(p, p) for p in printer_ids], coerce=int, required=False
            )

    def routes(self) -> dict[int | None, set[int]]:
        return {
            (None if sleutel == "klantbon" else int(sleutel)): set(
                self.cleaned_data[f"route_{sleutel}"]
            )
            for sleutel in self.sleutels
        }


class BrugForm(forms.Form):
    naam = forms.CharField(max_length=60)


class PrintInstellingenForm(forms.Form):
    klantbon_printen = forms.ChoiceField(choices=KassaSettings.KLANTBON_CHOICES)
    la_bij_contant = forms.BooleanField(required=False)


class ActieForm(forms.Form):
    """Welke knop is ingedrukt, en de id's uit de verborgen velden.

    Een ontbrekend of ongeldig id wordt ``None``; het opzoeken binnen de bakkerij doet de service.
    """

    action = forms.CharField(max_length=40, required=False)
    printer_id = forms.IntegerField(min_value=1, required=False)
    soort_id = forms.IntegerField(min_value=1, required=False)
    apparaat_id = forms.IntegerField(min_value=1, required=False)
    brug_id = forms.IntegerField(min_value=1, required=False)
    is_balie = forms.BooleanField(required=False)
    orders_tonen = forms.BooleanField(required=False)
    # Categorieën vooraan op dit toestel, komma-gescheiden slugs in volgorde (leeg = automatisch).
    snelle_categorieen = forms.CharField(max_length=600, required=False)

    def waarde(self, veld: str) -> object:
        self.is_valid()  # vult cleaned_data met alleen de geldige velden
        return self.cleaned_data.get(veld)

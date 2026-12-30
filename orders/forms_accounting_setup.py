"""Formulieren voor het koppelen en inrichten van een boekhoudpakket (ADR-0022)."""

from __future__ import annotations

from django import forms
from django.core.exceptions import ValidationError

from core.forms import TenantForm


class ExactDivisionForm(TenantForm):
    """Keuze van de Exact-administratie waarin MadeFlow boekt (bij meer dan één)."""

    division = forms.CharField(max_length=20)
    # Vanuit de boekhoudwizard: daarna terug naar de koppelstap in plaats van de tab.
    wizard = forms.BooleanField(required=False)

    def clean_division(self) -> str:
        value = str(self.cleaned_data["division"]).strip()
        if not value.isdigit():
            raise ValidationError("Kies een administratie.")
        return value


class SnelStartActivateForm(TenantForm):
    """De knop "Koppel met SnelStart": het vinkje waarmee de klant akkoord geeft op de scopes.

    Niet verplicht in het formulier zelf: zonder vinkje weigert ``activation_url`` met een
    melding (de regel staat in de service; het formulier leest alleen de invoer).
    """

    scopes_akkoord = forms.BooleanField(required=False)


class ReadbackAcceptForm(TenantForm):
    """De knop "Klopt zo" op een rode balk: welke soort en welke terugleesrijen de bakker zag."""

    kind = forms.ChoiceField(choices=[("gone", "verwijderd"), ("changed", "gewijzigd")])
    # Ruim: na een grote opruimactie in Exact kunnen er honderden rijen op de kaart staan.
    rows = forms.RegexField(regex=r"^\d{1,12}(,\d{1,12}){0,4999}$", max_length=65000)

    def clean_rows(self) -> list[int]:
        return sorted({int(part) for part in str(self.cleaned_data["rows"]).split(",")})


class AccountingDisconnectForm(TenantForm):
    """De knop Ontkoppelen: per "onbekende" dagomzet wat de bakker in het pakket zag (6h, 1a).

    ``gezien`` is ``<dagomzet>:<poging>:wel`` of ``...:niet``, met komma's; leeg mag. De poging
    is de laatste die de bakker zag. Of het antwoord compleet en actueel is, toetst de service.
    """

    gezien = forms.RegexField(
        regex=r"^\d{1,12}:\d{1,12}:(wel|niet)(,\d{1,12}:\d{1,12}:(wel|niet)){0,499}\Z",
        max_length=20000,
        required=False,
    )

    def clean_gezien(self) -> dict[int, tuple[int, bool]]:
        value = str(self.cleaned_data.get("gezien") or "")
        parts = [part.split(":") for part in value.split(",") if part]
        return {int(source): (int(attempt), answer == "wel") for source, attempt, answer in parts}


class ReconnectGapForm(TenantForm):
    """De keuze voor de dagen van tussendoor na opnieuw koppelen (COMMIT_6k, keuze 4a)."""

    keuze = forms.ChoiceField(choices=[("sturen", "Stuur ze"), ("zelf", "Zelf boeken")])

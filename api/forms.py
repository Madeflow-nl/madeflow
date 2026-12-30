"""Buitendeur van de kaart Agent-toegang (Django Forms, HTML-formulier; ADR-0002).

De API zelf gebruikt serializers; dit zijn de formulieren van de beheerkaart.
"""

from __future__ import annotations

from typing import Any

from django import forms
from django.utils.translation import gettext as _

from api.models import BOEKINGSDAG_APART, INKOOP_SCOPES, AgentScope
from api.services.agent_oproeplog import ACTIES, UITKOMSTEN
from api.services.agent_token import TOEGESTANE_LOOPTIJDEN
from core.email_fields import StrictEmailField


class AgentSleutelForm(forms.Form):
    """Nieuwe sleutel: naam, rechten, looptijd en een verse 2FA-code (besluit 4a)."""

    label = forms.CharField(max_length=40, strip=True)
    scopes = forms.MultipleChoiceField(choices=AgentScope.choices)
    dagen = forms.TypedChoiceField(
        choices=[(d, f"{d} dagen") for d in TOEGESTANE_LOOPTIJDEN], coerce=int, initial=90
    )
    code = forms.CharField(min_length=6, max_length=6, strip=True)
    boekingsproduct = forms.IntegerField(required=False, min_value=1)

    def clean(self) -> dict[str, Any]:
        data: dict[str, Any] = super().clean() or {}
        scopes = set(data.get("scopes") or [])
        if AgentScope.BESTELLINGEN_REGELS in scopes and AgentScope.BESTELLINGEN_LEZEN not in scopes:
            raise forms.ValidationError(
                _("Regels aanpassen kan alleen samen met bestellingen bekijken.")
            )
        if (
            AgentScope.CAPACITEIT_OVERRULEN in scopes
            and AgentScope.BESTELLINGEN_REGELS not in scopes
        ):
            raise forms.ValidationError(
                _("Een volle dag vullen kan alleen samen met regels aanpassen.")
            )
        if scopes & INKOOP_SCOPES:
            self._clean_inkoop(scopes, data.get("dagen"))
        if AgentScope.BOEKINGSDAG_DICHT in scopes:
            if len(scopes) > 1:
                raise forms.ValidationError(BOEKINGSDAG_APART)
            if not data.get("boekingsproduct"):
                raise forms.ValidationError("Kies het boekingsproduct van deze websitesleutel.")
        else:
            data["boekingsproduct"] = None
        return data

    @staticmethod
    def _clean_inkoop(scopes: set[str], dagen: int | None) -> None:
        """Inkoopsleutel: alleen inkooprechten en hooguit 30 dagen (ADR-0019 Regel 8)."""
        if not scopes <= INKOOP_SCOPES:
            raise forms.ValidationError(
                "Een inkoopsleutel kan geen andere rechten hebben; maak een aparte sleutel."
            )
        if AgentScope.INKOOP_SCHRIJVEN in scopes and AgentScope.INKOOP_LEZEN not in scopes:
            raise forms.ValidationError("Inkoop invoeren kan alleen samen met inkoop bekijken.")
        if dagen is not None and dagen > 30:
            raise forms.ValidationError("Een inkoopsleutel verloopt na hooguit 30 dagen.")


class AgentIntrekForm(forms.Form):
    """Eén sleutel intrekken; de service controleert tenant en eigenaar."""

    agent_intrekken = forms.IntegerField(min_value=1)


class AgentToegangForm(forms.Form):
    """De tenantvlag aan of uit (vinkje van de schakelaar)."""

    agent_aan = forms.BooleanField(required=False)


class AgentLogFilterForm(forms.Form):
    """Filters van "Wat deden de AI-assistenten"; een ongeldig veld valt weg, de rest telt."""

    sleutel = forms.IntegerField(required=False, min_value=1)
    actie = forms.ChoiceField(required=False, choices=[("", "")] + list(ACTIES.items()))
    uitkomst = forms.ChoiceField(required=False, choices=[("", "")] + list(UITKOMSTEN.items()))
    van = forms.DateField(required=False)
    tot = forms.DateField(required=False)
    pagina = forms.IntegerField(required=False, min_value=1)

    def bruikbaar(self) -> dict[str, Any]:
        """De geldige velden, ook als een ander veld ongeldig is."""
        self.is_valid()
        return {k: v for k, v in self.cleaned_data.items() if v not in (None, "")}


class AgentTerugzetForm(forms.Form):
    """Eén agent-wijziging terugzetten; de service controleert tenant, regel en toestand."""

    agent_terugzetten = forms.IntegerField(min_value=1)


class AgentVrijgevenForm(forms.Form):
    """Alle sleutels van pauze halen na een alarm (alleen de eigenaar, op de owner-tab)."""

    agent_vrijgeven = forms.BooleanField()


class AgentInstellingForm(forms.Form):
    """Ontvanger van het controlegetal en de groet onder klantmails (ADR-0019)."""

    agent_instelling = forms.CharField(widget=forms.HiddenInput, required=False)
    anker_ontvanger = StrictEmailField(required=False, max_length=254)
    mail_groet = forms.CharField(required=False, max_length=300, widget=forms.Textarea)

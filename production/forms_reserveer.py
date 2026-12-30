"""Buitendeur van reserveer direct: de keuze uit het venster plus naam, telefoon en e-mail.

De keuze komt als tekst ``"<product-id>:<aantal>,..."`` (zoals het venster hem in de link
zet). Het formulier toetst alleen vorm en grenzen; of het brood er nog ligt en van deze
bakkerij is, beslist de service onder slot (``production/services/reserveer_vandaag.py``).
"""

from __future__ import annotations

import re

from django import forms
from django.utils.translation import gettext_lazy as _

from core.email_fields import StrictEmailField

MAX_PRODUCTEN = 20
MAX_AANTAL = 99
_KEUZE = re.compile(r"^\d{1,10}:\d{1,3}(,\d{1,10}:\d{1,3})*$")


def lees_keuze(tekst: str) -> dict[int, int]:
    """``"12:1,15:2"`` -> ``{12: 1, 15: 2}``; ``ValueError`` bij een ongeldige vorm."""
    tekst = (tekst or "").strip()
    if not _KEUZE.match(tekst):
        raise ValueError("Ongeldige keuze.")
    keuze: dict[int, int] = {}
    for deel in tekst.split(","):
        pk, aantal = (int(x) for x in deel.split(":"))
        if aantal < 1 or aantal > MAX_AANTAL or pk in keuze:
            raise ValueError("Ongeldige keuze.")
        keuze[pk] = aantal
    if len(keuze) > MAX_PRODUCTEN:
        raise ValueError("Ongeldige keuze.")
    return keuze


class ReserveerForm(forms.Form):
    """Naam, telefoon en e-mail van de klant plus de keuze en een idempotentiesleutel."""

    keuze = forms.CharField(max_length=400, widget=forms.HiddenInput)
    sleutel = forms.UUIDField(widget=forms.HiddenInput)
    naam = forms.CharField(label=_("Naam"), max_length=200)
    telefoon = forms.CharField(label=_("Telefoon"), max_length=30)
    email = StrictEmailField(label=_("E-mail"), max_length=254)
    website = forms.CharField(required=False, widget=forms.HiddenInput)  # honeypot
    # Cloudflare Turnstile (templates/includes/_turnstile.html); de view toetst hem.
    turnstile_token = forms.CharField(required=False, max_length=4096, widget=forms.HiddenInput)

    def clean_keuze(self) -> dict[int, int]:
        try:
            return lees_keuze(self.cleaned_data["keuze"])
        except ValueError as exc:
            raise forms.ValidationError(_("Kies minstens één brood.")) from exc

    def clean_telefoon(self) -> str:
        telefoon: str = self.cleaned_data["telefoon"].strip()
        if len(re.sub(r"\D", "", telefoon)) < 8:
            raise forms.ValidationError(_("Vul een telefoonnummer in waarop we je kunnen bellen."))
        return telefoon

    def is_bot(self) -> bool:
        """Honeypot gevuld: stil weigeren, geen foutmelding die de bot iets leert."""
        return bool(self.data.get("website"))


class KeuzeForm(forms.Form):
    """Alleen de keuze uit de link van het venster (GET), of uit een afgewezen POST."""

    keuze = forms.CharField(max_length=400, required=False)

    def keuze_of_leeg(self) -> dict[int, int]:
        """De keuze als dict; een ontbrekende of ongeldige keuze is gewoon leeg."""
        if not self.is_valid():
            return {}
        try:
            return lees_keuze(self.cleaned_data["keuze"])
        except ValueError:
            return {}

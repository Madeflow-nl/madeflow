"""Forms voor de notifications-backoffice (mail-queue nooit-kwijt COMMIT_5b)."""

from __future__ import annotations

from typing import Any

from django import forms
from django.utils.translation import gettext as _

from core.forms import TenantModelForm
from notifications.models import Verzendmails
from notifications.services.verzendmail_tekst import INVULVELDEN, onbekende_invulvelden


class DeadLetterListForm(forms.Form):
    """Buitendeur voor de paginering van de niet-verzonden-mail-lijst.

    Enige input is het paginanummer uit de query-string. Een Form i.p.v. rauwe
    query-toegang in de view (ADR-0002); ongeldige/lege waarde valt stil terug
    op pagina 1 in de view.
    """

    page = forms.IntegerField(required=False, min_value=1)


class VerzendmailsForm(TenantModelForm):
    """Kaart "Mails bij verzenden" (docs/features/verzendkoppeling.md).

    Gebruik met ``prefix="vm"``: de kaart deelt het formulier van de bestelproces-tab.
    Een tekst met een onbekend invulveld wordt geweigerd met de lijst die wel kan.
    """

    kaart = forms.BooleanField(required=False)
    foto_weg = forms.BooleanField(required=False)

    class Meta:
        model = Verzendmails
        fields = [
            "ingepakt_aan",
            "foto",
            "ondertekening",
            "ingepakt_onderwerp",
            "ingepakt_tekst",
            "onderweg_onderwerp",
            "onderweg_tekst",
        ]

    def clean_foto(self) -> Any:
        """Nieuwe foto: rechtzetten (EXIF), metadata eruit, en bijsnijden tot een brede strook
        plus een vierkantje voor de groet (Gmail kan niet zelf bijsnijden). Bestaande foto blijft.
        """
        from branding.logo_processing import process_verzendmail_fotos

        foto = self.cleaned_data.get("foto")
        if not foto or not hasattr(foto, "content_type"):
            return foto
        strook, self._foto_rond = process_verzendmail_fotos(foto, name_prefix="verzendmail")
        return strook

    def _invulvelden(self, veld: str) -> str:
        tekst: str = self.cleaned_data.get(veld, "") or ""
        onbekend = onbekende_invulvelden(tekst)
        if onbekend:
            bruikbaar = ", ".join("{" + naam + "}" for naam in INVULVELDEN)
            raise forms.ValidationError(
                _("%(veld)s kennen we niet. Je kunt gebruiken: %(lijst)s.")
                % {"veld": "{" + onbekend[0] + "}", "lijst": bruikbaar}
            )
        return tekst.strip()

    def clean_ingepakt_onderwerp(self) -> str:
        return self._invulvelden("ingepakt_onderwerp")

    def clean_ingepakt_tekst(self) -> str:
        return self._invulvelden("ingepakt_tekst")

    def clean_onderweg_onderwerp(self) -> str:
        return self._invulvelden("onderweg_onderwerp")

    def clean_onderweg_tekst(self) -> str:
        return self._invulvelden("onderweg_tekst")

    def save(self, commit: bool = True) -> Any:
        instance = super().save(commit=False)
        rond = getattr(self, "_foto_rond", None)
        if rond is not None:
            instance.foto_rond = rond
        if self.cleaned_data.get("foto_weg"):
            instance.foto = None
            instance.foto_rond = None
        if commit:
            instance.save()
        return instance

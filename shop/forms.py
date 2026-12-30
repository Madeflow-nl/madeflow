"""Forms voor de webshop (publieke pagina's)."""

from __future__ import annotations

from typing import Any

from django import forms
from django.utils.translation import gettext_lazy as _

from core.email_fields import StrictEmailField
from core.forms import TenantModelForm

from .models import ContactBericht


class BoekLinkForm(forms.Form):
    """Querystring van de boeklink ``/boek/<id>/?opties=146,147`` (geen ``request.GET.get``).

    ``opties`` wordt een gesorteerde lijst unieke ints; alles wat geen getal is valt
    weg (ongeldig = leeg, nooit een fout voor de klant). Of een optie echt bij het
    product hoort, beslist ``bouw_boek_cart`` tenant-scoped.
    """

    MAX_OPTIES = 20

    opties = forms.CharField(required=False, max_length=200)

    def clean_opties(self) -> list[int]:
        raw = self.cleaned_data.get("opties") or ""
        ids = {int(part) for part in raw.split(",") if part.strip().isdigit()}
        return sorted(ids)[: self.MAX_OPTIES]


class MandateConfirmForm(forms.Form):
    """Het akkoord op de publieke bevestigpagina van een vaste bestelling.

    Twee velden en verder niets: de klant hoeft niets in te vullen wat het
    systeem al weet. ``akkoord`` is de machtiging zelf, dus verplicht; de service
    is het fail-closed vangnet voor callers die de deur overslaan. ``website``
    is een honeypot (echte bezoekers laten het leeg).
    """

    # Lui: de fout volgt de taal van het verzoek (juridische incassobatch 61T030).
    AKKOORD_VEREIST = _("Vink het vakje aan om je vaste bestelling te bevestigen.")

    akkoord = forms.BooleanField(
        required=True,
        error_messages={"required": AKKOORD_VEREIST},
    )
    website = forms.CharField(
        required=False,
        widget=forms.HiddenInput(attrs={"autocomplete": "off", "tabindex": "-1"}),
    )

    def clean_website(self) -> str:
        """Honeypot: gevuld betekent een bot, en die krijgt een validatiefout."""
        value = (self.cleaned_data.get("website") or "").strip()
        if value:
            raise forms.ValidationError("Ongeldige invoer.")
        return ""


class GuestActivationConfirmForm(forms.Form):
    """Bevestigknop voor een ingelogde klant op de activatiepagina van zijn vaste bestelling.

    Geen invoer: de toestemming gaf de klant al in de checkout, en wie hij is volgt uit
    zijn sessie. Alleen een honeypot (``website``), zodat een bot die formulieren
    afschiet er niet doorheen komt. De service toetst of het account bij de klant van
    de wens hoort.
    """

    website = forms.CharField(
        required=False,
        widget=forms.HiddenInput(attrs={"autocomplete": "off", "tabindex": "-1"}),
    )

    def clean_website(self) -> str:
        """Honeypot: gevuld betekent een bot, en die krijgt een validatiefout."""
        value = (self.cleaned_data.get("website") or "").strip()
        if value:
            raise forms.ValidationError("Ongeldige invoer.")
        return ""


class InvoicePayFocusForm(forms.Form):
    """``?methode=`` uit de QR op de factuur-PDF: welke knop vooraan staat.

    Alleen weergave. Ongeldig of leeg betekent: toon alles.
    """

    methode = forms.ChoiceField(choices=[("ideal", "iDEAL"), ("bitcoin", "Bitcoin")])


class InvoicePayMethodForm(forms.Form):
    """Betaalmethode-keuze op de publieke factuur-betaalpagina.

    De keuzes komen uit wat op dit moment echt open staat (Mollie-betaallink
    aanwezig, bitcoin-gate open). Fail-closed: een methode die niet in die lijst
    zit wordt geweigerd, ook als iemand het POST-veld zelf verzint.
    """

    method = forms.ChoiceField(choices=[])

    def __init__(self, *args: Any, available_methods: list[str], **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        field = self.fields["method"]
        assert isinstance(field, forms.ChoiceField)
        field.choices = [(m, m) for m in available_methods]


class OrderRetryMethodForm(forms.Form):
    """Betaalmethode-keuze op de mislukt-pagina van een webshop-order.

    Zelfde patroon als ``InvoicePayMethodForm``: de keuzes komen uit wat op dit
    moment echt openstaat voor deze bestelling, vers uit de database bepaald.
    Fail-closed: een methode die daar niet in zit wordt geweigerd, ook als iemand
    het POST-veld zelf verzint.

    Bewust een keuze en geen automatische herhaling van de eerdere methode: faalde
    bitcoin, dan wil de klant juist kunnen uitwijken naar iDEAL. Hem terugduwen in
    het pad dat net faalde is de slechtste uitkomst.

    Het veld is optioneel: een POST zonder methode (een oudere knop, een mail uit
    de wachtrij) valt terug op Mollie, precies zoals het altijd werkte. Alleen een
    methode die er WEL in staat maar niet openstaat wordt geweigerd.
    """

    method = forms.ChoiceField(choices=[], required=False)

    def __init__(self, *args: Any, available_methods: list[str], **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        field = self.fields["method"]
        assert isinstance(field, forms.ChoiceField)
        field.choices = [(m, m) for m in available_methods]


class ContactBerichtForm(TenantModelForm):
    """Contactformulier in het contactblok op de tenant-site.

    Honeypot ``website``: een verborgen veld dat een mens nooit invult maar een
    bot wel. Zelfde aanpak als bij de workshop-aanvraag; de view legt er een
    ratelimit overheen.
    """

    website = forms.CharField(
        required=False,
        widget=forms.HiddenInput(attrs={"autocomplete": "off", "tabindex": "-1"}),
    )
    # Het pad van de pagina waar het formulier stond, zodat we daar weer landen.
    # Alleen het pad: de view controleert het nog een keer tegen de eigen host,
    # want een open redirect is een phishing-ingang.
    terug = forms.CharField(required=False, max_length=200, widget=forms.HiddenInput)

    class Meta:
        model = ContactBericht
        fields = ["naam", "email", "bericht"]
        field_classes = {"email": StrictEmailField}
        widgets = {
            "naam": forms.TextInput(attrs={"placeholder": _("Je naam")}),
            "email": forms.EmailInput(attrs={"placeholder": _("Je e-mailadres")}),
            "bericht": forms.Textarea(
                attrs={"rows": 5, "placeholder": _("Waar kunnen we je mee helpen?")}
            ),
        }

    def clean(self) -> dict[str, Any]:
        cleaned: dict[str, Any] = super().clean() or {}
        if cleaned.get("website"):
            raise forms.ValidationError("Spam gedetecteerd.")
        return cleaned


class HerroepenPrefillForm(forms.Form):
    """Querystring van /herroepen/: alleen een bestelnummer om het veld voor te vullen.

    Wordt nooit gebruikt om iets op te zoeken; de template escapet de waarde.
    """

    bestelling = forms.CharField(max_length=30, required=False, strip=True)

    def bestelnummer(self) -> str:
        """Het schone nummer, of leeg als de querystring ongeldig is."""
        if not self.is_valid():
            return ""
        return str(self.cleaned_data.get("bestelling") or "")

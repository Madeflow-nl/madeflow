"""De buitendeur van de kassatelling: vijftien coupures, bankafdracht, reden.

Een Django-Form en geen DRF-Serializer: dit is een server-gerenderde pagina met
een gewone form-post en een PRG-redirect, zonder API-consument. Zie ADR-0002 en
de sectie "Lagen en paden" in `docs/plans/PLAN_KASSATELLING.md`.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from django import forms
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy

from core.forms import DutchDecimalField, TenantForm
from kassa.models import COUPURE_SLEUTELS
from kassa.models_kaslade import Kaslade
from kassa.services.kastelling_bedragen import coupures_naar_euro

# Briefjes lopen van 500 euro tot 5 euro, munten van 2 euro tot 1 cent.
COUPURE_BRIEFJES: tuple[str, ...] = COUPURE_SLEUTELS[:7]
COUPURE_MUNTEN: tuple[str, ...] = COUPURE_SLEUTELS[7:]

# Labels per coupure-sleutel (hele centen). Voluit, zodat een schermlezer niet
# alleen "50" hoort maar waar het over gaat.
COUPURE_LABELS: dict[str, str] = {
    "50000": "Aantal briefjes van 500 euro",
    "20000": "Aantal briefjes van 200 euro",
    "10000": "Aantal briefjes van 100 euro",
    "5000": "Aantal briefjes van 50 euro",
    "2000": "Aantal briefjes van 20 euro",
    "1000": "Aantal briefjes van 10 euro",
    "500": "Aantal briefjes van 5 euro",
    "200": "Aantal munten van 2 euro",
    "100": "Aantal munten van 1 euro",
    "50": "Aantal munten van 50 cent",
    "20": "Aantal munten van 20 cent",
    "10": "Aantal munten van 10 cent",
    "5": "Aantal munten van 5 cent",
    "2": "Aantal munten van 2 cent",
    "1": "Aantal munten van 1 cent",
}

# Dezelfde labels voor de schermen (kassa en backoffice), vertaalbaar. COUPURE_LABELS hierboven
# blijft Nederlands voor de PDF van de kassatelling (printwerk heeft een eigen taalregel).
COUPURE_LABELS_SCHERM: dict[str, Any] = {
    "50000": gettext_lazy("Aantal briefjes van 500 euro"),
    "20000": gettext_lazy("Aantal briefjes van 200 euro"),
    "10000": gettext_lazy("Aantal briefjes van 100 euro"),
    "5000": gettext_lazy("Aantal briefjes van 50 euro"),
    "2000": gettext_lazy("Aantal briefjes van 20 euro"),
    "1000": gettext_lazy("Aantal briefjes van 10 euro"),
    "500": gettext_lazy("Aantal briefjes van 5 euro"),
    "200": gettext_lazy("Aantal munten van 2 euro"),
    "100": gettext_lazy("Aantal munten van 1 euro"),
    "50": gettext_lazy("Aantal munten van 50 cent"),
    "20": gettext_lazy("Aantal munten van 20 cent"),
    "10": gettext_lazy("Aantal munten van 10 cent"),
    "5": gettext_lazy("Aantal munten van 5 cent"),
    "2": gettext_lazy("Aantal munten van 2 cent"),
    "1": gettext_lazy("Aantal munten van 1 cent"),
}


class KastellingForm(TenantForm):
    """Wat de gebruiker invult als hij de la geteld heeft.

    Vijftien coupure-aantallen (`coupure_<centen>`), de bankafdracht, een
    optionele reden, de verborgen id van de vorige telling en bij een allereerste
    telling ook het startbedrag en het beginmoment.

    Twee gedragskeuzes, expliciet:

    * **Een leeg coupure-veld telt als nul.** Wie geen briefjes van 500 in de la
      heeft, laat dat vakje leeg en hoeft er geen 0 in te typen. Zelfde keuze als
      `DagafsluitenForm` in `kassa/forms.py`.
    * **Het startbedrag en het beginmoment bestaan alleen bij een eerste
      telling.** Zonder `is_eerste_telling=True` worden die velden niet
      aangemaakt en negeert Django een meegepost `startbedrag` stilzwijgend. Bij
      elke volgende telling komen beide uit de ketting (het `restbedrag` en het
      `geteld_op` van de vorige telling) en mag het scherm ze dus niet kunnen
      overschrijven.

    Een coupure-aantal is een `IntegerField`, geen `DecimalField`: een halve
    briefje bestaat niet, en "2,5" geeft daardoor een nette veldfout in plaats
    van een verkeerd bedrag.

    De meervelds-regel hieronder (bankafdracht nooit hoger dan het getelde
    totaal, want je kunt geen geld wegbrengen dat er niet ligt) staat ook als
    fail-closed vangnet in `sla_telling_op` (`kassa/services/kastelling.py`),
    volgens ADR-0002 regel 2. Wijzig je hem hier, wijzig hem daar ook.
    De meldgrens-regel (reden verplicht boven de grens) staat bewust NIET hier:
    die hangt van het systeembedrag af, dat de service pas kent.
    """

    bankafdracht = DutchDecimalField(
        required=False,
        max_digits=10,
        decimal_places=2,
        min_value=Decimal("0"),
        label="Naar de bank gebracht",
        error_messages={"min_value": gettext_lazy("Kan niet negatief zijn.")},
    )
    reden = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
        label="Toelichting bij het verschil",
    )
    # Het vertrekpunt dat het scherm zag toen het werd opgebouwd: de id van de
    # vorige telling. Reist verborgen mee zodat `sla_telling_op` binnen zijn slot
    # kan zien of de ketting intussen verschoven is. Leeg = "er was nog geen
    # eerdere telling". Een id en geen tijdstip, omdat een datetime door de
    # browser en terug van tijdzone verandert en de vergelijking exact moet zijn.
    # Een verzonnen id levert geen risico op: de view zoekt hem tenant-gescoped op
    # en de service weigert zodra het vertrekpunt afwijkt van de werkelijkheid.
    vorige_telling_id = forms.IntegerField(required=False, widget=forms.HiddenInput)

    def __init__(self, *args: Any, is_eerste_telling: bool = False, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.is_eerste_telling = is_eerste_telling
        for sleutel in COUPURE_SLEUTELS:
            self.fields[f"coupure_{sleutel}"] = forms.IntegerField(
                min_value=0,
                required=False,
                initial=0,
                label=COUPURE_LABELS_SCHERM[sleutel],
                error_messages={
                    "min_value": gettext_lazy("Kan niet negatief zijn."),
                    "invalid": gettext_lazy("Vul een heel getal in."),
                },
            )
        if is_eerste_telling:
            # De eerste schakel van de ketting wordt met de hand gezet, en dat is
            # een bedrag PLUS een moment. Datum en tijd apart, niet als een
            # `datetime-local`: zo'n waarde reist zonder zone door de browser en
            # komt er een uur naast terug (dezelfde val als bij het ketting-
            # vertrekpunt). Deze twee velden combineert `cleaned_beginmoment()`
            # in de tijdzone van de bakkerij.
            self.fields["begindatum"] = forms.DateField(
                label="Vanaf welke dag telt het mee",
                error_messages={"invalid": gettext_lazy("Vul een geldige datum in.")},
            )
            self.fields["begintijd"] = forms.TimeField(
                label="Vanaf hoe laat",
                error_messages={
                    "invalid": gettext_lazy("Vul een geldige tijd in, bijvoorbeeld 18:30.")
                },
            )
            self.fields["startbedrag"] = DutchDecimalField(
                max_digits=10,
                decimal_places=2,
                min_value=Decimal("0"),
                label="Wat lag er als wisselgeld in de kassalade toen je begon",
                error_messages={"min_value": gettext_lazy("Kan niet negatief zijn.")},
            )

    def rijen(self) -> list[tuple[str, forms.BoundField]]:
        """Elke coupure-sleutel met zijn bound veld, in telvolgorde, voor de template."""
        return [(sleutel, self[f"coupure_{sleutel}"]) for sleutel in COUPURE_SLEUTELS]

    def groepen(self) -> list[dict[str, Any]]:
        """De coupures in twee kolommen: briefjes links, munten rechts.

        Puur weergave-indeling voor het telscherm; de grens ligt bij het briefje
        van vijf euro, zoals je ze ook uit de la haalt.
        """
        return [
            {"titel": titel, "slug": slug, "rijen": [(s, self[f"coupure_{s}"]) for s in sleutels]}
            for titel, slug, sleutels in (
                (gettext("Briefjes"), "briefjes", COUPURE_BRIEFJES),
                (gettext("Munten"), "munten", COUPURE_MUNTEN),
            )
        ]

    def cleaned_coupures(self) -> dict[str, int]:
        """`{sleutel: aantal}` uit de schoongemaakte velden; een leeg veld is nul."""
        coupures: dict[str, int] = {}
        for sleutel in COUPURE_SLEUTELS:
            waarde = self.cleaned_data.get(f"coupure_{sleutel}")
            coupures[sleutel] = int(waarde) if waarde is not None else 0
        return coupures

    def totaal_geteld(self) -> Decimal:
        """Wat er volgens de ingevulde coupures in de la lag."""
        return coupures_naar_euro(self.cleaned_coupures())

    def cleaned_beginmoment(self) -> datetime | None:
        """Het gekozen beginmoment als aware datetime, of None buiten een eerste telling.

        Datum en tijd komen apart binnen en worden hier in de tijdzone van de
        bakkerij samengevoegd. Zo staat er precies het moment op het scherm dat
        de teller bedoelde, en niet een uur ernaast.
        """
        if not self.is_eerste_telling:
            return None
        datum = self.cleaned_data.get("begindatum")
        tijd = self.cleaned_data.get("begintijd")
        if datum is None or tijd is None:
            return None
        return timezone.make_aware(datetime.combine(datum, tijd))

    def cleaned_bankafdracht(self) -> Decimal:
        """De bankafdracht; een leeg veld is nul euro, niet None."""
        waarde = self.cleaned_data.get("bankafdracht")
        return Decimal(waarde) if waarde is not None else Decimal("0.00")

    def clean(self) -> dict[str, Any]:
        cleaned: dict[str, Any] = super().clean() or {}
        if self.errors:
            # Bij een veldfout is het getelde totaal niet betrouwbaar; de
            # meervelds-regel zou dan een tweede, verwarrende fout stapelen.
            return cleaned

        beginmoment = self.cleaned_beginmoment()
        if beginmoment is not None and beginmoment > timezone.now():
            self.add_error("begindatum", gettext("Het beginmoment kan niet in de toekomst liggen."))

        afdracht = cleaned.get("bankafdracht") or Decimal("0.00")
        if afdracht > self.totaal_geteld():
            self.add_error(
                "bankafdracht",
                gettext(
                    "Je kunt niet meer naar de bank brengen dan er geteld in de kassalade ligt."
                ),
            )
        return cleaned


class KastellingLijstForm(forms.Form):
    """GET-form voor de lijst met eerdere tellingen: valideert de paginering.

    Geen `TenantForm`: dit leest alleen de querystring en raakt geen tenant-data.
    Een ontbrekende of ongeldige `page` valt terug op 1; een te hoog getal
    clamp't `Paginator.get_page` verder. Zo staat er geen kale `request.GET.get`
    in de view (ADR-0002). Zelfde patroon als `PayoutListForm` in
    `payments/forms.py`.
    """

    page = forms.IntegerField(required=False, min_value=1)

    @property
    def page_number(self) -> int:
        """Het gevraagde paginanummer, of 1 bij ontbreken of ongeldig."""
        if self.is_valid():
            nummer: int = self.cleaned_data.get("page") or 1
            return nummer
        return 1


class KasladeKeuzeForm(TenantForm):
    """Welke la er geteld wordt (PLAN_KASLADES). Alleen actieve lades van deze bakkerij."""

    la = forms.IntegerField(required=False)

    def gekozen(self) -> Kaslade | None:
        """De gekozen actieve la van deze bakkerij, of None (onbekend, vreemd of niet gekozen)."""
        if not self.is_valid() or self.tenant is None or not self.cleaned_data.get("la"):
            return None
        gevonden: Kaslade | None = Kaslade.objects.filter(
            tenant=self.tenant, actief=True, pk=self.cleaned_data["la"]
        ).first()
        return gevonden

"""Forms voor de sourcing-overzichten (de buitendeur, ADR-0002).

``MassabalansPeriodeForm`` is de periode-selector van het massabalans-scherm: een
read-only GET-filter (van/tot + presets). De view leest nooit zelf ``request.GET`` -
de keuze loopt via ``cleaned_data`` zodat een ongeldige datum een nette terugval geeft
i.p.v. een crash. De periode-grenzen worden via ``timezone.localdate()`` afgeleid
(determinisme-guardrail: bevriesbaar in tests, geen ``date.today()``).
"""

from __future__ import annotations

import calendar
from datetime import date
from typing import Any

from django import forms
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy, pgettext_lazy

from products.models import Product
from recipes.models import Ingredient
from sourcing.models import Levering, LeveringStatus, Supplier
from sourcing.services.levering_bevestigen import MIN_REDEN_LENGTE

MAANDEN_NL = [
    "",
    "januari",
    "februari",
    "maart",
    "april",
    "mei",
    "juni",
    "juli",
    "augustus",
    "september",
    "oktober",
    "november",
    "december",
]


def maand_range(d: date) -> tuple[date, date]:
    """Eerste t/m laatste dag van de maand waarin ``d`` valt."""
    laatste = calendar.monthrange(d.year, d.month)[1]
    return date(d.year, d.month, 1), date(d.year, d.month, laatste)


def vorige_maand_range(d: date) -> tuple[date, date]:
    """Eerste t/m laatste dag van de maand vóór die van ``d``."""
    jaar, maand = (d.year - 1, 12) if d.month == 1 else (d.year, d.month - 1)
    return maand_range(date(jaar, maand, 1))


def kwartaal_range(d: date) -> tuple[date, date]:
    """Eerste t/m laatste dag van het kalenderkwartaal waarin ``d`` valt."""
    eerste_maand = (d.month - 1) // 3 * 3 + 1
    laatste_maand = eerste_maand + 2
    laatste_dag = calendar.monthrange(d.year, laatste_maand)[1]
    return date(d.year, eerste_maand, 1), date(d.year, laatste_maand, laatste_dag)


class MassabalansPeriodeForm(forms.Form):
    """Periode-keuze voor het massabalans-scherm (default = huidige maand)."""

    HUIDIGE_MAAND = "huidige_maand"
    VORIGE_MAAND = "vorige_maand"
    KWARTAAL = "kwartaal"
    AANGEPAST = "aangepast"

    PRESET_CHOICES = [
        (HUIDIGE_MAAND, gettext_lazy("Deze maand")),
        (VORIGE_MAAND, gettext_lazy("Vorige maand")),
        (KWARTAAL, gettext_lazy("Dit kwartaal")),
        (AANGEPAST, gettext_lazy("Aangepaste periode")),
    ]

    preset = forms.ChoiceField(choices=PRESET_CHOICES, required=False)
    van = forms.DateField(
        required=False, error_messages={"invalid": gettext_lazy("Ongeldige begindatum.")}
    )
    tot = forms.DateField(
        required=False, error_messages={"invalid": gettext_lazy("Ongeldige einddatum.")}
    )

    @staticmethod
    def default_range() -> tuple[date, date]:
        """De terugval-periode (huidige maand) - ook gebruikt bij ongeldige invoer."""
        return maand_range(timezone.localdate())

    def _preset_range(self, preset: str, today: date) -> tuple[date, date]:
        if preset == self.VORIGE_MAAND:
            return vorige_maand_range(today)
        if preset == self.KWARTAAL:
            return kwartaal_range(today)
        return maand_range(today)

    def clean(self) -> dict[str, Any]:
        """Los de keuze op tot een concrete ``(start, end)`` in ``cleaned_data``.

        Een volledig ingevuld van/tot-paar telt als aangepaste periode (bookmarkbaar);
        anders stuurt de preset (default huidige maand). ``van`` na ``tot`` is een fout.
        """
        cleaned: dict[str, Any] = super().clean() or {}
        today = timezone.localdate()
        van = cleaned.get("van")
        tot = cleaned.get("tot")

        if van and tot:
            if van > tot:
                raise forms.ValidationError({"tot": _("De einddatum ligt vóór de begindatum.")})
            cleaned["preset"] = self.AANGEPAST
            cleaned["start"], cleaned["end"] = van, tot
            return cleaned

        preset = cleaned.get("preset") or self.HUIDIGE_MAAND
        cleaned["preset"] = preset
        cleaned["start"], cleaned["end"] = self._preset_range(preset, today)
        return cleaned


class TraceTerugForm(forms.Form):
    """Buitendeur voor trace terug: kies een product + bakdag (tenant-scoped GET-filter)."""

    product = forms.ModelChoiceField(
        queryset=Product.objects.none(),
        label=gettext_lazy("Product"),
        error_messages={"required": gettext_lazy("Kies een product.")},
    )
    bakdag = forms.DateField(
        label=gettext_lazy("Bakdag"),
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        error_messages={"invalid": gettext_lazy("Ongeldige bakdag.")},
    )

    def __init__(self, *args: Any, tenant: Any = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if tenant is not None:
            self.fields["product"].queryset = (  # type: ignore[attr-defined]
                Product.objects.filter(
                    tenant=tenant, is_active=True, recipe__isnull=False
                ).order_by("name")
            )


class TraceVooruitForm(forms.Form):
    """Buitendeur voor trace vooruit: kies een bevestigde levering (tenant-scoped GET-filter)."""

    levering = forms.ModelChoiceField(
        queryset=Levering.objects.none(),
        label=pgettext_lazy("inkomend", "Levering"),
        error_messages={"required": gettext_lazy("Kies een levering.")},
    )

    def __init__(self, *args: Any, tenant: Any = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if tenant is not None:
            self.fields["levering"].queryset = (  # type: ignore[attr-defined]
                Levering.objects.filter(tenant=tenant, status=LeveringStatus.BEVESTIGD)
                .select_related("supplier")
                .order_by("-leveringsdatum", "-created_at")
            )


class FactuurregelLeveringForm(forms.Form):
    """Buitendeur voor "maak een levering van deze factuurregel" (de inhaalslag).

    De bakker kiest welk ingredient deze factuurregel is; de rest (aantal, eenheid, datum)
    komt van de factuur zelf. Tenant-scoped: alleen eigen, actieve ingredienten.
    """

    ingredient = forms.ModelChoiceField(
        queryset=Ingredient.objects.none(),
        label=gettext_lazy("Ingredient"),
        error_messages={"required": gettext_lazy("Kies een ingredient.")},
    )

    def __init__(self, *args: Any, tenant: Any = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if tenant is not None:
            self.fields["ingredient"].queryset = Ingredient.objects.filter(  # type: ignore[attr-defined]
                tenant=tenant, is_active=True
            ).order_by(
                "name"
            )


class FactuurLeverancierForm(forms.Form):
    """Buitendeur voor het zetten of corrigeren van de leverancier op een inkoopfactuur.

    Nodig omdat de AI de kop kan misleze, of helemaal geen leverancier vindt. Zonder die
    correctie zoekt het afstemscherm bij de verkeerde (of bij geen) leverancier naar
    leveringen, en lijkt alles ongedekt. Tenant-scoped.
    """

    supplier = forms.ModelChoiceField(
        queryset=Supplier.objects.none(),
        label=gettext_lazy("Leverancier"),
        error_messages={"required": gettext_lazy("Kies een leverancier.")},
    )

    def __init__(self, *args: Any, tenant: Any = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if tenant is not None:
            self.fields["supplier"].queryset = Supplier.objects.filter(  # type: ignore[attr-defined]
                tenant=tenant, is_active=True
            ).order_by(
                "name"
            )


class LeveringBevestigForm(forms.Form):
    """Buitendeur voor "klopt dit? ja" op het reviewscherm (``bevestig_levering``).

    Zonder velden is het een gewone bevestiging. Raakt de levering een grens, dan kan de
    bakker ``toch`` aanzetten met een reden; die reden is dan verplicht en komt in het log.
    De service toetst de grenzen zelf; dit form toetst alleen de vorm.
    """

    toch = forms.BooleanField(required=False)
    reden = forms.CharField(required=False, max_length=500, strip=True)
    antwoorden = forms.JSONField(required=False)

    def clean_antwoorden(self) -> dict[str, str]:
        ruw = self.cleaned_data.get("antwoorden") or {}
        if not isinstance(ruw, dict) or not all(isinstance(w, str) for w in ruw.values()):
            raise forms.ValidationError("Ongeldige antwoorden.")
        return ruw

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        if data.get("toch") and len(data.get("reden") or "") < MIN_REDEN_LENGTE:
            raise forms.ValidationError(
                f"Geef een reden van minstens {MIN_REDEN_LENGTE} tekens om toch te bevestigen."
            )
        return data


class FactuurPrijzenForm(forms.Form):
    """Buitendeur voor "Prijzen overnemen": de antwoorden op de vragen over onlogische prijzen.

    Elke vraag is een groep keuzerondjes met als naam ``vraag:<sleutel>``. Welke vragen er zijn
    weet alleen de service; die toetst ook of het antwoord bij de vraag hoort.
    """

    VOORVOEGSEL = "vraag:"

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        data["antwoorden"] = {
            naam.removeprefix(self.VOORVOEGSEL): str(waarde)
            for naam, waarde in self.data.items()
            if naam.startswith(self.VOORVOEGSEL)
        }
        return data

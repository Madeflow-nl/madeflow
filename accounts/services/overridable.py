"""Registry van per-klant overridable account-velden.

Single source of truth voor welke velden op `CustomerAccount` overrulebaar zijn,
gedeeld door:
- de dispatch-form `CustomerAccountSettingsForm` (validatie + widget per veld)
- de service-laag `save_account_setting` / `reset_account_setting` (whitelist)
- de view-laag (URL-routing whitelist tegen mass-assignment)
- de overrides-tabel-partial (template-loop renders rijen)

Toevoegen van een nieuw overridable veld is een mechanische operatie: voeg
één `FieldSpec`-entry toe aan `OVERRIDABLE_FIELDS` en zorg dat het modelveld
`{key}_override` bestaat op `CustomerAccount`.

Convention:
- Registry-key heeft GEEN `_override` suffix (leesbaarheid in template + URL).
- Model-attribuut op `CustomerAccount` heeft WEL `_override` suffix.
- `category_default_attr` wijst naar het overeenkomstige attribuut op
  `PriceCategory` dat de inherit-waarde bevat.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext, gettext_lazy, gettext_noop

from core.constants import MAX_ORDER_CUTOFF_DAYS

# Ruim boven elke echte bestelling; vangt een tikfout als 1500 in plaats van 15.
MAX_SMALL_ORDER_THRESHOLD = 999

FULFILMENT_MODE_CHOICES = [
    ("", gettext_lazy("Categorie-instelling")),
    ("pickup_only", gettext_lazy("Alleen afhalen")),
    ("delivery_only", gettext_lazy("Alleen bezorgen")),
    ("pickup_and_delivery", gettext_lazy("Afhalen en bezorgen")),
]

# Dag kiezen bij bezorgen (docs/features/verzenden-per-post.md): driewaardig,
# leeg = volgt de klantgroep, anders ja (klant kiest een dag) of nee (op de post).
BEZORGDAG_KIEZEN_CHOICES = [
    ("", gettext_lazy("Categorie-instelling")),
    ("ja", gettext_lazy("Klant kiest een dag")),
    ("nee", gettext_lazy("Op de post, geen dag")),
]


def bezorgdag_kiezen_label(value: object) -> str:
    """Leesbare weergave van een bezorgdag_kiezen-waarde (None = geen eigen keuze)."""
    if value is None:
        return ""
    return gettext("Klant kiest een dag") if value else gettext("Op de post, geen dag")


INVOICE_FREQUENCY_CHOICES_LIST = [
    ("manual", gettext_lazy("Handmatig")),
    ("weekly", gettext_lazy("Wekelijks")),
    ("biweekly", gettext_lazy("Tweewekelijks")),
    ("monthly", gettext_lazy("Maandelijks")),
]

REMINDER_WEEKDAY_CHOICES = [
    ("0", gettext_lazy("Maandag")),
    ("1", gettext_lazy("Dinsdag")),
    ("2", gettext_lazy("Woensdag")),
    ("3", gettext_lazy("Donderdag")),
    ("4", gettext_lazy("Vrijdag")),
    ("5", gettext_lazy("Zaterdag")),
    ("6", gettext_lazy("Zondag")),
]


class _Unset:
    """Sentinel voor een niet-gezette `FieldSpec.inherit_marker`.

    Onderscheidt "marker bewust None" (nullable veld) van "marker vergeten".
    De detectie-motor (`accounts/services/override_query.py`) faalt fail-closed
    op een is_override-veld dat deze sentinel nog draagt.
    """

    def __repr__(self) -> str:
        return "<UNSET>"


UNSET = _Unset()


@dataclass(frozen=True)
class FieldSpec:
    """Specificatie voor één bewerkbaar account-veld.

    `is_override` onderscheidt twee soorten:
    - True (default): klantgroep-default overrulen. Modelveld heet
      `{key}_override`. Inherit-marker is "" (CharField) of None (DecimalField).
    - False: direct account-attribuut (geen "inherit"-state). Modelveld heet
      gelijk aan de registry-key. Bedoeld voor facturatie-velden.

    `group` clustert velden voor de UI ("override" of "facturatie").
    `category_default_attr` is alleen relevant bij is_override=True.
    `inherit_marker` is de waarde die "volgt de klantgroep" betekent: "" voor de
    CharField-override, None voor de nullable overrides. Verplicht bij
    is_override=True (anders fail-closed in de detectie-motor), genegeerd bij
    is_override=False.
    """

    form_field: forms.Field
    label: str
    category_default_attr: str
    validator: Callable[[object], None]
    is_override: bool = True
    group: str = "override"
    modal_help: str = ""
    inherit_marker: object = UNSET
    # Weergave in de overrides-tabel; None = de ruwe waarde tonen.
    display: Callable[[object], str] | None = None


def attr_name_for(key: str) -> str:
    """Modelveld op CustomerAccount voor een registry-key.

    Override-velden hebben `_override` suffix; facturatie-velden zijn direct.
    """
    spec = OVERRIDABLE_FIELDS[key]
    return f"{key}_override" if spec.is_override else key


def _validate_fulfilment_mode(value: object) -> None:
    if value in ("", None):
        return
    allowed = {choice[0] for choice in FULFILMENT_MODE_CHOICES if choice[0]}
    if value not in allowed:
        raise ValidationError(gettext("Onbekende bezorgmodus."))


def _validate_non_negative_decimal(value: object) -> None:
    if value is None or value == "":
        return
    try:
        decimal_value = Decimal(str(value))
    except (TypeError, ValueError):
        raise ValidationError(gettext("Ongeldig bedrag.")) from None
    if decimal_value < 0:
        raise ValidationError(gettext("Bedrag mag niet negatief zijn."))


def _validate_small_order_threshold(value: object) -> None:
    if value is None or value == "":
        return
    try:
        stuks = int(str(value))
    except (TypeError, ValueError):
        raise ValidationError(gettext("Ongeldig aantal stuks.")) from None
    if stuks < 1 or stuks > MAX_SMALL_ORDER_THRESHOLD:
        raise ValidationError(
            gettext("Het aantal stuks moet tussen 1 en %(max)s liggen.")
            % {"max": MAX_SMALL_ORDER_THRESHOLD}
        )


def _validate_order_cutoff_days(value: object) -> None:
    if value is None or value == "":
        return
    try:
        days = int(str(value))
    except (TypeError, ValueError):
        raise ValidationError(gettext("Ongeldig aantal dagen.")) from None
    if days < 0 or days > MAX_ORDER_CUTOFF_DAYS:
        raise ValidationError(
            gettext("Besteltijd moet tussen 0 en %(max)s dagen liggen.")
            % {"max": MAX_ORDER_CUTOFF_DAYS}
        )


def _validate_invoice_frequency(value: object) -> None:
    allowed = {choice[0] for choice in INVOICE_FREQUENCY_CHOICES_LIST}
    if value not in allowed:
        raise ValidationError(gettext("Onbekende facturatie-frequentie."))


def _validate_payment_term_days(value: object) -> None:
    if value is None or value == "":
        raise ValidationError(gettext("Betaaltermijn is verplicht."))
    try:
        days = int(str(value))
    except (TypeError, ValueError):
        raise ValidationError(gettext("Ongeldig aantal dagen.")) from None
    if days < 1 or days > 365:
        raise ValidationError(gettext("Betaaltermijn moet tussen 1 en 365 dagen zijn."))


def _validate_reminder_days(value: object) -> None:
    if value in (None, ""):
        return
    if not isinstance(value, list | tuple):
        raise ValidationError(gettext("Herinneringsdagen moet een lijst zijn."))
    allowed = {str(i) for i in range(7)}
    int_allowed = set(range(7))
    for day in value:
        day_str = str(day)
        if day_str not in allowed and day not in int_allowed:
            raise ValidationError(gettext("Ongeldige weekdag: %(dag)s.") % {"dag": day})


def _validate_optional_bool(value: object) -> None:
    if value is not None and not isinstance(value, bool):
        raise ValidationError(gettext("Verwacht ja, nee of leeg."))


def _validate_bool(value: object) -> None:
    if not isinstance(value, bool):
        raise ValidationError(gettext("Verwacht True of False."))


def _validate_discount_percentage(value: object) -> None:
    if value is None or value == "":
        return
    try:
        pct = Decimal(str(value))
    except (TypeError, ValueError):
        raise ValidationError(gettext("Ongeldig percentage.")) from None
    if pct < 0:
        raise ValidationError(gettext("Korting mag niet negatief zijn."))
    if pct > 100:
        raise ValidationError(gettext("Korting mag niet boven 100%% liggen.") % {})


def _validate_invoice_start_date(value: object) -> None:
    if value in (None, ""):
        raise ValidationError(gettext("Volgende factuurdatum is verplicht."))
    if isinstance(value, date):
        parsed = value
    else:
        try:
            parsed = date.fromisoformat(str(value))
        except (TypeError, ValueError):
            raise ValidationError(gettext("Ongeldige datum.")) from None
    if parsed < date.today():
        raise ValidationError(gettext("De volgende factuurdatum mag niet in het verleden liggen."))


OVERRIDABLE_FIELDS: dict[str, FieldSpec] = {
    "fulfilment_mode": FieldSpec(
        form_field=forms.ChoiceField(
            choices=FULFILMENT_MODE_CHOICES,
            required=False,
            widget=forms.Select(attrs={"class": "form-input"}),
        ),
        label=gettext_noop("Bezorgmodus"),
        category_default_attr="fulfilment_mode",
        validator=_validate_fulfilment_mode,
        inherit_marker="",
        modal_help=gettext_noop(
            "Hoe deze klant bestellingen ontvangt. Leeg = volgt de klantgroep."
        ),
    ),
    "bezorgdag_kiezen": FieldSpec(
        form_field=forms.TypedChoiceField(
            choices=BEZORGDAG_KIEZEN_CHOICES,
            coerce=lambda v: v == "ja",
            empty_value=None,
            required=False,
            widget=forms.Select(attrs={"class": "form-input"}),
        ),
        label=gettext_noop("Dag kiezen bij bezorgen"),
        category_default_attr="bezorgdag_kiezen",
        validator=_validate_optional_bool,
        inherit_marker=None,
        modal_help=gettext_noop(
            "Kiest deze klant bij bezorgen zelf een dag, of versturen we op de "
            "eerstvolgende verzenddag? Leeg = volgt de klantgroep."
        ),
        display=bezorgdag_kiezen_label,
    ),
    "free_shipping_threshold": FieldSpec(
        form_field=forms.DecimalField(
            max_digits=8,
            decimal_places=2,
            min_value=Decimal("0"),
            required=False,
            widget=forms.NumberInput(attrs={"class": "form-input", "step": "0.01", "min": "0"}),
        ),
        label=gettext_noop("Gratis verzending vanaf"),
        category_default_attr="free_shipping_threshold",
        validator=_validate_non_negative_decimal,
        inherit_marker=None,
        modal_help=gettext_noop(
            "Bedrag waarboven verzending gratis is. Leeg = volgt de klantgroep."
        ),
    ),
    "minimum_order_amount": FieldSpec(
        form_field=forms.DecimalField(
            max_digits=8,
            decimal_places=2,
            min_value=Decimal("0"),
            required=False,
            widget=forms.NumberInput(attrs={"class": "form-input", "step": "0.01", "min": "0"}),
        ),
        label=gettext_noop("Minimaal bestelbedrag"),
        category_default_attr="minimum_order_amount",
        validator=_validate_non_negative_decimal,
        inherit_marker=None,
        modal_help=gettext_noop(
            "Minimaal bedrag voordat deze klant kan afrekenen. Leeg = volgt de klantgroep."
        ),
    ),
    "order_cutoff_days": FieldSpec(
        form_field=forms.IntegerField(
            min_value=0,
            max_value=MAX_ORDER_CUTOFF_DAYS,
            required=False,
            widget=forms.NumberInput(attrs={"class": "form-input", "step": "1", "min": "0"}),
        ),
        label=gettext_noop("Besteltijd dagen vooraf"),
        category_default_attr="order_cutoff_days",
        validator=_validate_order_cutoff_days,
        inherit_marker=None,
        modal_help=gettext_noop(
            "Hoeveel dagen van tevoren deze klant moet bestellen. Het uiterlijke "
            "tijdstip komt van de klantgroep. Leeg = volgt de klantgroep."
        ),
    ),
    # ── Facturatie-velden (direct attribuut op CustomerAccount, geen _override) ──
    "allows_on_account": FieldSpec(
        form_field=forms.BooleanField(
            required=False, widget=forms.CheckboxInput(attrs={"class": "form-checkbox"})
        ),
        label=gettext_noop("Op rekening kopen"),
        category_default_attr="",
        validator=_validate_bool,
        is_override=False,
        group="facturatie",
        modal_help=gettext_noop("Mag deze klant op rekening kopen en achteraf betalen?"),
    ),
    "payment_term_days": FieldSpec(
        form_field=forms.IntegerField(
            min_value=1,
            max_value=365,
            widget=forms.NumberInput(attrs={"class": "form-input", "min": "1", "max": "365"}),
        ),
        label=gettext_noop("Betaaltermijn (dagen)"),
        category_default_attr="",
        validator=_validate_payment_term_days,
        is_override=False,
        group="facturatie",
        modal_help=gettext_noop("Binnen hoeveel dagen een factuur betaald moet zijn."),
    ),
    "invoice_frequency": FieldSpec(
        form_field=forms.ChoiceField(
            choices=INVOICE_FREQUENCY_CHOICES_LIST,
            widget=forms.Select(attrs={"class": "form-input"}),
        ),
        label=gettext_noop("Facturatie-frequentie"),
        category_default_attr="",
        validator=_validate_invoice_frequency,
        is_override=False,
        group="facturatie",
        modal_help=gettext_noop("Hoe vaak facturen voor deze klant worden aangemaakt."),
    ),
    "auto_send_invoice": FieldSpec(
        form_field=forms.BooleanField(
            required=False, widget=forms.CheckboxInput(attrs={"class": "form-checkbox"})
        ),
        label=gettext_noop("Factuur automatisch versturen"),
        category_default_attr="",
        validator=_validate_bool,
        is_override=False,
        group="facturatie",
        modal_help=gettext_noop("Facturen automatisch mailen zodra ze definitief zijn."),
    ),
    "reminder_days": FieldSpec(
        form_field=forms.MultipleChoiceField(
            choices=REMINDER_WEEKDAY_CHOICES,
            required=False,
            widget=forms.CheckboxSelectMultiple,
        ),
        label=gettext_noop("Herinnering versturen op"),
        category_default_attr="",
        validator=_validate_reminder_days,
        is_override=False,
        group="facturatie",
        modal_help=gettext_noop("Op welke weekdagen betaalherinneringen worden verstuurd."),
    ),
    # ── Per-klant korting (direct attribuut, geen _override) ──
    "discount_percentage": FieldSpec(
        form_field=forms.DecimalField(
            max_digits=5,
            decimal_places=2,
            min_value=Decimal("0"),
            max_value=Decimal("100"),
            required=False,
            widget=forms.NumberInput(
                attrs={"class": "form-input", "step": "0.01", "min": "0", "max": "100"}
            ),
        ),
        label=gettext_noop("Korting (%)"),
        category_default_attr="",
        validator=_validate_discount_percentage,
        is_override=False,
        group="facturatie",
        modal_help=gettext_noop(
            "Persoonlijke korting bovenop de prijscategorie. Leeg = geen extra korting."
        ),
    ),
    "discount_includes_options": FieldSpec(
        form_field=forms.BooleanField(
            required=False, widget=forms.CheckboxInput(attrs={"class": "form-checkbox"})
        ),
        label=gettext_noop("Korting ook over opties"),
        category_default_attr="",
        validator=_validate_bool,
        is_override=False,
        group="facturatie",
        modal_help=gettext_noop("Korting ook toepassen op opties (bv. snijden)."),
    ),
    "discount_includes_shipping": FieldSpec(
        form_field=forms.BooleanField(
            required=False, widget=forms.CheckboxInput(attrs={"class": "form-checkbox"})
        ),
        label=gettext_noop("Korting ook over verzending"),
        category_default_attr="",
        validator=_validate_bool,
        is_override=False,
        group="facturatie",
        modal_help=gettext_noop("Korting ook toepassen op verzendkosten."),
    ),
    # Toeslag kleine bestelling (docs/features/kleine-bestelling-toeslag.md): direct
    # account-attribuut, er is (nog) geen klantgroep-waarde om te volgen.
    "small_order_threshold": FieldSpec(
        form_field=forms.IntegerField(
            min_value=1,
            max_value=MAX_SMALL_ORDER_THRESHOLD,
            required=False,
            widget=forms.NumberInput(attrs={"class": "form-input", "step": "1", "min": "1"}),
        ),
        label=gettext_noop("Toeslag onder aantal stuks"),
        category_default_attr="",
        validator=_validate_small_order_threshold,
        is_override=False,
        group="facturatie",
        modal_help=gettext_noop(
            "Een bezorgbestelling met minder stuks dan dit aantal krijgt de toeslag "
            "kleine bestelling. Leeg = geen toeslag."
        ),
    ),
    "small_order_fee": FieldSpec(
        form_field=forms.DecimalField(
            max_digits=8,
            decimal_places=2,
            min_value=Decimal("0"),
            required=False,
            widget=forms.NumberInput(attrs={"class": "form-input", "step": "0.01", "min": "0"}),
        ),
        label=gettext_noop("Toeslag kleine bestelling (incl. btw)"),
        category_default_attr="",
        validator=_validate_non_negative_decimal,
        is_override=False,
        group="facturatie",
        modal_help=gettext_noop(
            "Bedrag dat bovenop de bezorgkosten komt, zonder klantkorting. Leeg = geen toeslag."
        ),
    ),
    "next_invoice_date": FieldSpec(
        form_field=forms.DateField(
            widget=forms.DateInput(attrs={"type": "date", "class": "form-input"}),
        ),
        label=gettext_noop("Volgende factuurdatum"),
        category_default_attr="",
        validator=_validate_invoice_start_date,
        is_override=False,
        group="facturatie",
        modal_help=gettext_noop(
            "De eerstvolgende datum waarop een verzamelfactuur wordt aangemaakt; "
            "het ritme telt vanaf deze datum door."
        ),
    ),
}

ALLOWED_OVERRIDE_FIELDS: frozenset[str] = frozenset(OVERRIDABLE_FIELDS.keys())

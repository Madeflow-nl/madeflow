"""Pickup location model and validators."""

from __future__ import annotations

import re
from datetime import date
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils.dates import WEEKDAYS
from django.utils.formats import date_format
from django.utils.translation import get_language, gettext, gettext_lazy, pgettext

from core.managers import TenantQuerySet
from core.storage import tenant_upload_path
from core.translation_models import weiger_vertaalde_weergave
from core.validators import validate_open_days as validate_open_days  # noqa: PLC0414

if TYPE_CHECKING:
    from core.models import Tenant  # noqa: F401


def validate_opening_schedule(value: dict[str, Any]) -> None:
    """Validate opening_schedule JSON structure.

    Expected format:
    {
        "1": {"open": true, "from": "08:00", "until": "17:00"},
        ...
        "7": {"open": false, "from": "", "until": ""}
    }
    """
    if not isinstance(value, dict):
        raise ValidationError(gettext("opening_schedule moet een dict zijn."))

    valid_keys = {str(i) for i in range(1, 8)}
    if value and set(value.keys()) != valid_keys:
        raise ValidationError(gettext("opening_schedule moet keys '1' t/m '7' bevatten."))

    time_pattern = re.compile(r"^\d{2}:\d{2}$")

    for key, day_data in value.items():
        if not isinstance(day_data, dict):
            raise ValidationError(gettext("Dag %(dag)s: waarde moet een dict zijn.") % {"dag": key})

        required_keys = {"open", "from", "until"}
        if set(day_data.keys()) != required_keys:
            raise ValidationError(
                gettext("Dag %(dag)s: moet keys 'open', 'from', 'until' bevatten.") % {"dag": key}
            )

        if not isinstance(day_data["open"], bool):
            raise ValidationError(
                gettext("Dag %(dag)s: 'open' moet een boolean zijn.") % {"dag": key}
            )

        if day_data["open"]:
            if not time_pattern.match(day_data["from"]) or not time_pattern.match(
                day_data["until"]
            ):
                raise ValidationError(
                    gettext("Dag %(dag)s: tijden moeten HH:MM formaat zijn.") % {"dag": key}
                )
            if day_data["from"] >= day_data["until"]:
                raise ValidationError(
                    gettext("Dag %(dag)s: 'from' moet voor 'until' liggen.") % {"dag": key}
                )


#: Zoveel komende extra dagen mag de bakker instellen (formulier, ``parse_extra_open_days``).
MAX_EXTRA_OPEN_DAYS = 30
#: Harde grens op wat er in totaal opgeslagen staat: komende dagen plus de recente
#: verleden dagen die het formulier bewaart voor oude orders.
MAX_EXTRA_OPEN_DAYS_STORED = 90
_TIME_PATTERN = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def validate_extra_open_days(value: dict[str, Any]) -> None:
    """Valideer ``extra_open_days``: losse datums waarop de locatie extra open is.

    Verwachte vorm: ``{"2026-12-23": {"from": "08:00", "until": "13:00"}}``.
    """
    if not isinstance(value, dict):
        raise ValidationError(gettext("extra_open_days moet een dict zijn."))
    if len(value) > MAX_EXTRA_OPEN_DAYS_STORED:
        raise ValidationError(
            gettext("Maximaal %(aantal)s extra open dagen opgeslagen per locatie.")
            % {"aantal": MAX_EXTRA_OPEN_DAYS_STORED}
        )
    for key, hours in value.items():
        _validate_extra_open_day(key, hours)


def _validate_extra_open_day(key: object, hours: object) -> None:
    try:
        parsed = date.fromisoformat(key) if isinstance(key, str) else None
    except ValueError:
        parsed = None
    if parsed is None or parsed.isoformat() != key:
        raise ValidationError(
            gettext("Extra open dag %(dag)s: datum moet JJJJ-MM-DD zijn.") % {"dag": repr(key)}
        )
    if not isinstance(hours, dict) or set(hours.keys()) != {"from", "until"}:
        raise ValidationError(
            gettext("Extra open dag %(dag)s: moet keys 'from' en 'until' bevatten.") % {"dag": key}
        )
    start, end = hours["from"], hours["until"]
    if not all(isinstance(t, str) and _TIME_PATTERN.match(t) for t in (start, end)):
        raise ValidationError(
            gettext("Extra open dag %(dag)s: tijden moeten HH:MM formaat zijn.") % {"dag": key}
        )
    if start >= end:
        raise ValidationError(
            gettext("Extra open dag %(dag)s: 'from' moet voor 'until' liggen.") % {"dag": key}
        )


_DAY_SHORT = ["ma", "di", "wo", "do", "vr", "za", "zo"]
_DAY_FULL = ["maandag", "dinsdag", "woensdag", "donderdag", "vrijdag", "zaterdag", "zondag"]
_MONTH_SHORT_NL = [
    "jan",
    "feb",
    "mrt",
    "apr",
    "mei",
    "jun",
    "jul",
    "aug",
    "sep",
    "okt",
    "nov",
    "dec",
]


def _day_abbr() -> dict[int, str]:
    """Dagafkorting per ISO-weekdag in de actieve taal (73T006); NL woordelijk "Ma" t/m "Zo"."""
    return {
        1: pgettext("weekdag kort", "Ma"),
        2: pgettext("weekdag kort", "Di"),
        3: pgettext("weekdag kort", "Wo"),
        4: pgettext("weekdag kort", "Do"),
        5: pgettext("weekdag kort", "Vr"),
        6: pgettext("weekdag kort", "Za"),
        7: pgettext("weekdag kort", "Zo"),
    }


class PickupLocationQuerySet(TenantQuerySet):
    """Queryset voor afhaallocaties met de beschikbaarheidsperiode."""

    def bookable_on(self, today: date) -> PickupLocationQuerySet:
        """Actieve locaties waarvan de periode op ``today`` nog niet voorbij is.

        Een locatie waarvan de periode nog moet beginnen telt wel mee: de klant
        bestelt vooruit. Alleen ``available_until`` vóór ``today`` valt af.
        """
        return self.filter(is_active=True).filter(
            models.Q(available_until__isnull=True) | models.Q(available_until__gte=today)
        )


class PickupLocation(models.Model):
    """
    Represents a location where orders can be picked up.

    PickupLocation is a proper entity (not just a raw string), allowing
    for filtering, grouping, and management of locations.
    """

    LOCATION_TYPE_CHOICES = [
        ("shop", gettext_lazy("Winkel")),
        ("market", gettext_lazy("Markt")),
        ("reseller", gettext_lazy("Afhaalpunt")),
        ("other", gettext_lazy("Locatie")),
    ]

    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="pickup_locations",
    )
    type = models.CharField(
        max_length=20,
        choices=LOCATION_TYPE_CHOICES,
        default="other",
        help_text="Type of pickup location",
    )
    name = models.CharField(
        max_length=200,
        help_text='Location name (e.g., "Main Shop", "Saturday Market")',
    )
    address = models.TextField(blank=True, help_text="Optional address")
    is_active = models.BooleanField(default=True, help_text="Whether location is currently active")
    # Eigen verkooppunt (markt, tweede winkel): de bakker bestelt hier zelf voor,
    # zonder omzet. Staat los van afhalen; ``bookable_on`` kijkt er niet naar.
    # Zie docs/features/eigen-verkooppunten.md.
    is_eigen_verkooppunt = models.BooleanField(
        default=False,
        db_default=False,
        help_text="Eigen verkooppunt: interne bestellingen zonder omzet.",
    )
    open_days = models.JSONField(
        default=list,
        blank=True,
        validators=[validate_open_days],
        help_text="Weekdays this location is available (ISO: 1=Monday, 7=Sunday). Empty = all days.",
    )
    available_from = models.DateField(
        null=True,
        blank=True,
        help_text="Eerste afhaaldag van een tijdelijke locatie. Leeg = geen begin.",
    )
    available_until = models.DateField(
        null=True,
        blank=True,
        help_text="Laatste afhaaldag van een tijdelijke locatie. Leeg = geen einde.",
    )
    extra_open_days = models.JSONField(
        default=dict,
        blank=True,
        validators=[validate_extra_open_days],
        help_text=(
            "Losse datums waarop de locatie extra open is, met tijden: "
            "{'2026-12-23': {'from': '08:00', 'until': '13:00'}}"
        ),
    )
    phone = models.CharField(
        max_length=50,
        blank=True,
        help_text="Phone number for this location",
    )
    opening_hours = models.CharField(
        max_length=200,
        blank=True,
        help_text="Opening hours as free text (e.g. 'Wo+Vr 8-17, Za 8-14'). Empty = not shown.",
    )
    opening_schedule = models.JSONField(
        default=dict,
        blank=True,
        validators=[validate_opening_schedule],
        help_text=(
            "Gestructureerde openingstijden per dag: "
            "{'1': {'open': true, 'from': '08:00', 'until': '17:00'}, ...}"
        ),
    )
    is_winkel = models.BooleanField(
        default=False,
        help_text=(
            "Dit is de winkel van de bakkerij (hooguit een per bakkerij). De "
            "winkelpot leest hier of de winkel open is en tot hoe laat."
        ),
    )
    google_location_name = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text=(
            "Google resource-naam (locations/...) waaraan deze locatie gekoppeld is. "
            "Leeg = niet gekoppeld."
        ),
    )
    image = models.ImageField(
        upload_to=tenant_upload_path("locations/"),
        blank=True,
        null=True,
        help_text="Photo of the location. If empty, a placeholder is shown.",
    )
    excluded_payment_methods: models.JSONField[list[str]] = models.JSONField(
        default=list,
        blank=True,
        help_text="Betaalmethodes die niet beschikbaar zijn op deze locatie.",
    )
    time_slots_enabled = models.BooleanField(
        default=False,
        help_text="Tijdsblokken voor afhaal aan of uit voor deze locatie.",
    )
    slot_capacity_override = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        help_text=(
            "Overschrijft de standaard slot-capaciteit van de bakkerij voor deze locatie. "
            "Leeg = bakkerij-default gebruiken."
        ),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = PickupLocationQuerySet.as_manager()

    class Meta:
        ordering = ["name"]
        unique_together = [("tenant", "name")]
        indexes = [
            models.Index(fields=["tenant", "is_active"]),
            models.Index(fields=["type"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant"],
                condition=models.Q(is_winkel=True),
                name="pickuplocation_een_winkel_per_tenant",
            ),
        ]

    def __str__(self) -> str:
        """Return the location name as string representation."""
        return self.name

    @property
    def is_temporary(self) -> bool:
        """Heeft deze locatie een beschikbaarheidsperiode (begin, einde of beide)."""
        return self.available_from is not None or self.available_until is not None

    def is_within_period(self, on_date: date) -> bool:
        """Valt ``on_date`` binnen de periode. Zonder periode altijd waar."""
        if self.available_from is not None and on_date < self.available_from:
            return False
        return self.available_until is None or on_date <= self.available_until

    def is_open_on(self, on_date: date) -> bool:
        """Single source voor "kan hier op deze datum afgehaald worden".

        Combineert de vaste weekdagen (``open_days``, leeg = elke dag) en de extra
        open dagen (``extra_open_days``) met de beschikbaarheidsperiode. Sluitingen (mededelingen) zitten hier bewust
        niet in: die lopen via ``announcements.services.blocked_dates_for``.
        """
        if not self.is_regular_open_day(on_date) and not self.is_extra_open_on(on_date):
            return False
        return self.is_within_period(on_date)

    def is_regular_open_day(self, on_date: date) -> bool:
        """Valt ``on_date`` op een vaste open weekdag (``open_days``, leeg = elke dag)."""
        return not self.open_days or on_date.isoweekday() in self.open_days

    def is_extra_open_on(self, on_date: date) -> bool:
        """Staat ``on_date`` in de extra open dagen. Zegt niets over periode of sluiting."""
        return on_date.isoformat() in (self.extra_open_days or {})

    def extra_days_between(self, start: date, end: date) -> list[date]:
        """Extra open dagen in [start, end], oplopend en binnen de beschikbaarheidsperiode."""
        days = (date.fromisoformat(key) for key in (self.extra_open_days or {}))
        return sorted(d for d in days if start <= d <= end and self.is_within_period(d))

    def upcoming_extra_days(self, today: date) -> list[dict[str, Any]]:
        """Extra open dagen vanaf ``today``, oplopend: ``[{"date", "from", "until"}]``."""
        rows = [
            {"date": date.fromisoformat(key), "from": hours["from"], "until": hours["until"]}
            for key, hours in (self.extra_open_days or {}).items()
        ]
        return sorted((r for r in rows if r["date"] >= today), key=lambda r: r["date"])

    def opening_hours_on(self, on_date: date) -> str:
        """Openingstijden voor één afhaaldatum.

        Op een extra open dag de tijden van die dag ("Wo 23 dec 08:00-13:00"),
        anders de gewone weektekst (``formatted_opening_hours``).
        """
        hours = (self.extra_open_days or {}).get(on_date.isoformat())
        if not hours:
            return self.formatted_opening_hours
        # Dag en maand in de actieve taal (73T006). NL vast "Wo 23 dec"; de andere
        # talen via de datumopmaak van Django.
        if (get_language() or "nl").startswith("nl"):
            day_month = f"{on_date.day} {_MONTH_SHORT_NL[on_date.month - 1]}"
        else:
            day_month = date_format(on_date, "j M")
        day = f"{_day_abbr()[on_date.isoweekday()]} {day_month}"
        return f"{day} {hours['from']}-{hours['until']}"

    @property
    def open_day_labels(self) -> list[str]:
        """Dagnamen voor de dagblokjes in de webshop, in de volgorde van ``open_days``.

        Eén afhaaldag voluit ("vrijdag"), anders kort ("vr", "za"): bij één
        blokje is er ruimte en is de hele naam duidelijker. Alleen weergave in de
        actieve taal (44T009): NL woordelijk zoals altijd; EN/DE/FR voluit via de
        weekdagnamen van Django ("Friday", "Freitag", "vendredi") en kort via
        ``_day_abbr`` ("Fr", "Ve"). ``open_days`` zelf blijft ongewijzigd.
        """
        days = self.open_days or []
        if (get_language() or "nl").startswith("nl"):
            names = _DAY_FULL if len(days) == 1 else _DAY_SHORT
            return [names[day - 1] for day in days]
        if len(days) == 1:
            return [str(WEEKDAYS[days[0] - 1])]
        abbr = _day_abbr()
        return [abbr[day] for day in days]

    @property
    def formatted_opening_hours(self) -> str:
        """Render opening_schedule als leesbare tekst.

        Groepeert opeenvolgende dagen met dezelfde tijden.
        Bijv: "Ma-Vr 08:00-17:00, Za 09:00-16:00"
        """
        if not self.opening_schedule:
            return self.opening_hours  # fallback naar vrije tekst

        # Dagafkorting in de actieve taal (73T006); NL woordelijk "Ma" t/m "Zo".
        day_abbr = _day_abbr()
        groups: list[tuple[list[int], str]] = []

        for day_num in range(1, 8):
            day_data = self.opening_schedule.get(str(day_num), {})
            if not day_data.get("open"):
                continue
            time_str = f"{day_data['from']}-{day_data['until']}"
            if groups and groups[-1][1] == time_str and groups[-1][0][-1] == day_num - 1:
                groups[-1][0].append(day_num)
            else:
                groups.append(([day_num], time_str))

        if not groups:
            return ""

        parts = []
        for days, time_str in groups:
            if len(days) == 1:
                parts.append(f"{day_abbr[days[0]]} {time_str}")
            else:
                parts.append(f"{day_abbr[days[0]]}-{day_abbr[days[-1]]} {time_str}")

        return ", ".join(parts)

    def get_image_url(self) -> str:
        """Return uploaded image URL, or Google Static Maps fallback, or empty string.

        Fallback chain:
        1. Uploaded image (self.image) - always wins
        2. Google Static Maps based on address - when GOOGLE_PLACES_API_KEY is set
        3. Empty string - template handles final fallback
        """
        if self.image:
            return str(self.image.url)

        if not self.address:
            return ""

        api_key = getattr(settings, "GOOGLE_PLACES_API_KEY", "")
        if not api_key:
            return ""

        from urllib.parse import quote_plus

        address_encoded = quote_plus(self.address.replace("\n", ", "))
        return (
            f"https://maps.googleapis.com/maps/api/staticmap"
            f"?center={address_encoded}"
            f"&zoom=13&size=600x300&scale=2"
            f"&markers=color:red%7C{address_encoded}"
            f"&key={api_key}"
        )

    def clean(self) -> None:
        """Validate excluded_payment_methods, extra open days and the availability period."""
        super().clean()
        from orders.validators import validate_payment_method_codes

        validate_payment_method_codes(self.excluded_payment_methods)
        validate_extra_open_days(self.extra_open_days)
        if (
            self.available_from is not None
            and self.available_until is not None
            and self.available_until < self.available_from
        ):
            raise ValidationError(
                {"available_until": gettext("De einddatum mag niet vóór de begindatum liggen.")}
            )

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Save the location, syncing open_days from opening_schedule."""
        weiger_vertaalde_weergave(self)
        if self.opening_schedule:
            self.open_days = [int(k) for k, v in self.opening_schedule.items() if v.get("open")]
        super().save(*args, **kwargs)

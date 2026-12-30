"""DoughPool, DoughPoolMember, DoughPoolOverride - het deegplafond in kilo's.

De deegpot draait het bestaande plafond-denken om: niet een aantal stuks per
product, maar de kilo's deeg die de bakker die dag maakt, verdeeld over de
producten die eruit komen. Zie `docs/features/deegcap-automatisch.md`.

Dit bestand bevat alleen de opslag en de vorm-bewaking. De berekening
(deeggewicht, venster, verdeling, de laag in de engine) leeft in
`products/services/`.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from itertools import combinations
from typing import Any

from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext

from core.managers import TenantQuerySet

_WEEKDAY_KEYS = {str(i) for i in range(1, 8)}
_DAY_KEYS = {"bakes", "kilos", "serves"}


def _dagnaam(dag: int) -> str:
    """Naam van de weekdag (1 = maandag) in de actieve taal; Nederlands: "maandag"."""
    from production.weekdag_namen import weekdag_naam

    return weekdag_naam(dag - 1)


def _parse_kilos(day: str, raw: Any) -> Decimal:
    """Lees de kilo's van een bakdag als Decimal, of gooi ValidationError.

    Bewust alleen een string: JSON kent geen decimaal type, en een float zou
    80.1 kg stilletjes als 80.09999... opslaan.
    """
    if not isinstance(raw, str):
        raise ValidationError(
            gettext("Dag %(dag)s: 'kilos' moet een string zijn, bijvoorbeeld '80.000'.")
            % {"dag": day}
        )
    try:
        kilos = Decimal(raw)
    except (InvalidOperation, ValueError) as exc:
        raise ValidationError(
            gettext("Dag %(dag)s: 'kilos' is geen geldig getal.") % {"dag": day}
        ) from exc
    if kilos < 0:
        raise ValidationError(
            gettext("Dag %(dag)s: 'kilos' mag niet negatief zijn.") % {"dag": day}
        )
    return kilos


def _validate_serves(day: str, raw: Any) -> list[int]:
    """Controleer de afhaaldagen die deze bakdag bedient."""
    if not isinstance(raw, list):
        raise ValidationError(gettext("Dag %(dag)s: 'serves' moet een lijst zijn.") % {"dag": day})
    for entry in raw:
        if not isinstance(entry, int) or isinstance(entry, bool) or not 1 <= entry <= 7:
            raise ValidationError(
                gettext("Dag %(dag)s: 'serves' mag alleen weekdagen 1 t/m 7 bevatten.")
                % {"dag": day}
            )
    if len(set(raw)) != len(raw):
        raise ValidationError(
            gettext("Dag %(dag)s: 'serves' bevat een dubbele weekdag.") % {"dag": day}
        )
    return list(raw)


def _validate_bake_day(day: str, day_data: Any) -> list[int]:
    """Controleer een losse bakdag en geef de afhaaldagen terug die hij bedient."""
    if not isinstance(day_data, dict):
        raise ValidationError(gettext("Dag %(dag)s: waarde moet een dict zijn.") % {"dag": day})
    if set(day_data.keys()) != _DAY_KEYS:
        raise ValidationError(
            gettext("Dag %(dag)s: moet keys 'bakes', 'kilos', 'serves' bevatten.") % {"dag": day}
        )
    if not isinstance(day_data["bakes"], bool):
        raise ValidationError(gettext("Dag %(dag)s: 'bakes' moet een boolean zijn.") % {"dag": day})

    kilos = _parse_kilos(day, day_data["kilos"])
    serves = _validate_serves(day, day_data["serves"])

    if not day_data["bakes"]:
        # Fail-closed: een niet-bakdag met kilo's of afhaaldagen is tegenstrijdig
        # en zou de venster-service een venster laten vinden dat niet bestaat.
        if kilos != 0 or serves:
            raise ValidationError(
                gettext("Dag %(dag)s: geen bakdag, dus 'kilos' 0 en 'serves' leeg.") % {"dag": day}
            )
        return []

    if kilos == 0:
        raise ValidationError(
            gettext("Dag %(dag)s: bakdag zonder kilo's; zet 'bakes' uit of vul kilo's in.")
            % {"dag": day}
        )
    if not serves:
        raise ValidationError(
            gettext("Dag %(dag)s: bakdag zonder afhaaldagen; 'serves' mag niet leeg zijn.")
            % {"dag": day}
        )
    return serves


def _validate_genest(per_bakdag: dict[str, set[int]]) -> None:
    """Twee bakken die een afhaaldag delen moeten genest zijn.

    Een bijbak vult een grotere bak aan: vrijdag voor zaterdag en zondag, en
    zaterdag er nog wat bij voor de zondag. De dagen van de bijbak zitten dan in
    die van de hoofdbak.

    Overlappen ze maar half (vrijdag voor za+zo, zaterdag voor zo+ma), dan is
    niet meer eenduidig welke bak een order draagt, en zou de teller op de ene
    dag afhangen van een gok over de andere. Fail-closed: dat weigeren we, in
    plaats van een getal te tonen dat van een aanname afhangt.
    """
    for eerste, tweede in combinations(sorted(per_bakdag), 2):
        a, b = per_bakdag[eerste], per_bakdag[tweede]
        if a & b and not (a <= b or b <= a):
            # Dagnamen en geen nummers: deze melding komt in het inrichtscherm te
            # staan, en een bakker leest daar dagen, geen weekdag-getallen.
            gedeeld = ", ".join(_dagnaam(d) for d in sorted(a & b))
            raise ValidationError(
                gettext(
                    "Je bakt op %(eerste)s en op %(tweede)s allebei voor %(gedeeld)s, maar geen "
                    "van beide bakt voor alle dagen van de ander. Laat de kleinste bak alleen "
                    "dagen bedienen die de grotere ook doet, anders is niet te bepalen uit "
                    "welke bak een bestelling komt."
                )
                % {
                    "eerste": _dagnaam(int(eerste)),
                    "tweede": _dagnaam(int(tweede)),
                    "gedeeld": gedeeld,
                }
            )


def _buren(per_bakdag: dict[str, set[int]], dag: int, offset: int) -> list[tuple[int, int]]:
    """De dagen die direct met *dag* samenhangen, met hun offset in dagen.

    Vooruit: is *dag* een bakdag, dan liggen zijn afhaaldagen 0 tot 6 dagen
    later. Terug: wordt *dag* bediend door een bak, dan ligt die bak evenveel
    dagen eerder.
    """
    gevonden: list[tuple[int, int]] = []
    for bakdag_key, serves in per_bakdag.items():
        bakdag = int(bakdag_key)
        if bakdag == dag:
            gevonden.extend((s, offset + (s - bakdag) % 7) for s in serves)
        elif dag in serves:
            gevonden.append((bakdag, offset - (dag - bakdag) % 7))
    return gevonden


def _validate_binnen_een_week(per_bakdag: dict[str, set[int]]) -> None:
    """Bakken die met elkaar samenhangen moeten binnen zeven dagen passen.

    Een bak ligt op of voor de dag die hij bedient, dus elke bak schuift zijn
    afhaaldagen vooruit. Bedienen twee bakken elkaars dagen over de weekgrens
    heen (zaterdag bakt voor maandag, maandag bakt weer voor de zaterdag daarna),
    dan schuift die groep elke ronde een week op en heeft hij geen einde: de
    rekening die de bakken bij een afhaaldag zoekt zou eeuwig doorlopen. Zo'n
    schema herhaalt zich ook niet netjes per week, dus het is aan de voordeur
    fout, niet alleen in de rekening.

    Werkt op weekdagen, niet op datums: de weekdagen zijn er zeven, dus deze
    sluiting eindigt altijd.
    """
    offsets: dict[int, int] = {}
    for start in sorted(int(dag) for dag in per_bakdag):
        if start in offsets:
            continue
        offsets[start] = 0
        groep = [start]
        te_doen = [start]
        while te_doen:
            dag = te_doen.pop()
            for buur, offset in _buren(per_bakdag, dag, offsets[dag]):
                if buur not in offsets:
                    offsets[buur] = offset
                    groep.append(buur)
                    te_doen.append(buur)
                elif offsets[buur] != offset:
                    _weiger_te_lange_groep(groep)
        if max(offsets[dag] for dag in groep) - min(offsets[dag] for dag in groep) > 6:
            _weiger_te_lange_groep(groep)


def _weiger_te_lange_groep(groep: list[int]) -> None:
    namen = ", ".join(_dagnaam(dag) for dag in sorted(set(groep)))
    raise ValidationError(
        gettext(
            "De bakdagen en afhaaldagen %(namen)s hangen met elkaar samen en beslaan samen meer "
            "dan een week. Zo blijft het deeg zichzelf doorschuiven naar de week erna en is er "
            "geen bak meer bij een afhaaldag te vinden. Laat een bak alleen dagen bedienen die "
            "binnen zeven dagen na die bak liggen zonder weer terug te bakken."
        )
        % {"namen": namen}
    )


def validate_bake_schedule(value: dict[str, Any]) -> None:
    """Valideer de vorm van bake_schedule.

    Verwacht formaat, met keys "1" (maandag) t/m "7" (zondag)::

        {
            "3": {"bakes": true, "kilos": "80.000", "serves": [4, 5]},
            "1": {"bakes": false, "kilos": "0", "serves": []},
            ...
        }

    Per bakdag: bakt de bakker die dag, hoeveel kilo, en welke afhaaldagen
    daaruit bediend worden. Twee bakdagen MOGEN dezelfde afhaaldag bedienen,
    zolang de een alle dagen van de ander dekt (een bijbak vult aan):
    vrijdag voor zaterdag en zondag, en zaterdag nog een bijbak voor zondag. Die
    kilo's tellen dan op voor zondag, terwijl zaterdag alleen de vrijdagbak ziet
    (een bak ligt altijd op of voor de dag die hij bedient). Zie
    ``products/services/dough_window.py``.
    """
    if not isinstance(value, dict):
        raise ValidationError(gettext("bake_schedule moet een dict zijn."))

    if value and set(value.keys()) != _WEEKDAY_KEYS:
        raise ValidationError(gettext("bake_schedule moet keys '1' t/m '7' bevatten."))

    per_bakdag: dict[str, set[int]] = {}
    for day, day_data in value.items():
        serves = _validate_bake_day(day, day_data)
        if serves:
            per_bakdag[day] = set(serves)
    _validate_genest(per_bakdag)
    _validate_binnen_een_week(per_bakdag)


class DoughPool(models.Model):
    """Een basisdeeg met een plafond in kilo's, gedeeld door meerdere producten."""

    objects: models.Manager[DoughPool] = TenantQuerySet.as_manager()

    name = models.CharField(max_length=100)
    recipe = models.ForeignKey(
        "recipes.Recipe",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="dough_pools",
        help_text=(
            "Het basisdeeg-recept. Wordt alleen gebruikt om leden voor te stellen, "
            "nooit om het deeggewicht mee te berekenen."
        ),
    )
    is_active = models.BooleanField(default=True)
    bake_schedule = models.JSONField(
        default=dict,
        blank=True,
        validators=[validate_bake_schedule],
        help_text=(
            "Weekschema per bakdag: "
            "{'3': {'bakes': true, 'kilos': '80.000', 'serves': [4, 5]}, ...}"
        ),
    )
    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="dough_pools",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "products"
        unique_together = [("tenant", "name")]

    def __str__(self) -> str:
        return self.name


class DoughPoolMember(models.Model):
    """Een product dat uit een deegpot komt.

    Uniek op (tenant, product): een product hoort bij hoogstens een pot.
    Bewust zonder conditie op `DoughPool.is_active`, want die staat op een ander
    model en is niet in een database-constraint te vangen. Een pot op inactief
    zetten laat het lidmaatschap dus staan, zodat weer aanzetten geen
    herinrichting kost.
    """

    objects: models.Manager[DoughPoolMember] = TenantQuerySet.as_manager()

    pool = models.ForeignKey(
        DoughPool,
        on_delete=models.CASCADE,
        related_name="members",
    )
    product = models.ForeignKey(
        "products.Product",
        on_delete=models.CASCADE,
        related_name="dough_pool_memberships",
        help_text="Het product op capacity-root-niveau (de parent bij varianten).",
    )
    manual_dough_grams = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        null=True,
        blank=True,
        help_text=(
            "Handmatig deeggewicht per stuk, voor een product zonder stuksgewicht. "
            "Leeg betekent: reken het uit het stuksgewicht."
        ),
    )
    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="dough_pool_members",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "products"
        unique_together = [("tenant", "product")]
        constraints = [
            # Fail-closed vangnet (ADR-0002 regel 2): geldt op elk schrijfpad,
            # niet alleen de buitendeur. 0 gram zou het product oneindig
            # verkoopbaar maken binnen de pot.
            models.CheckConstraint(
                condition=models.Q(manual_dough_grams__isnull=True)
                | models.Q(manual_dough_grams__gt=0),
                name="doughpoolmember_manual_grams_positive",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.pool.name} - {self.product.name}"


class DoughPoolOverride(models.Model):
    """Handmatige uitzondering op de kilo's van een pot voor een losse datum.

    Wint van het weekschema. Nul kilo betekent: die dag geen deeg uit deze pot,
    bijvoorbeeld op een feestdag.
    """

    objects: models.Manager[DoughPoolOverride] = TenantQuerySet.as_manager()

    pool = models.ForeignKey(
        DoughPool,
        on_delete=models.CASCADE,
        related_name="overrides",
    )
    date = models.DateField(db_index=True)
    kilos = models.DecimalField(max_digits=7, decimal_places=3)
    tenant = models.ForeignKey(
        "core.Tenant",
        on_delete=models.CASCADE,
        related_name="dough_pool_overrides",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "products"
        unique_together = [("pool", "date")]
        indexes = [models.Index(fields=["tenant", "date"])]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(kilos__gte=0),
                name="doughpooloverride_kilos_not_negative",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.pool.name} - {self.date} ({self.kilos} kg)"

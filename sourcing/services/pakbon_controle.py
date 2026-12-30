"""Rekencontrole van een pakbon: klopt aantal x prijs met het bedrag op de regel?

Dit is de kern van "nooit meer stil een verschoven prijs". Een pakbonregel heeft drie
niveaus (colli x stuks per colli x inhoud) en een prijs die per binnenste stuk, per kilo,
per colli of als regeltotaal bedoeld kan zijn. Welke van die vier het is, blijkt uit de
bedrag-kolom: 1 doos x 90 eieren x 0,58 = 52,20 kan alleen per stuk zijn. Lukt geen enkele
lezing, dan is de regel rood en gaat hij nooit stil de administratie in.

Pure functies: geen ORM, geen opslag, geen side-effects. De invoer is een kleine frozen
dataclass, zodat de worker (COMMIT_5b), de edit-services en het eval-command allemaal
dezelfde rekenweg gebruiken en niet ieder een eigen variant.

Tolerantie is één cent (ADR-0006: een verschil van hooguit 1 cent is bewust en uitlegbaar);
twee cent is rood. Alles in ``Decimal``, nooit afronden onderweg.

Vier interpretaties, plus één uitzondering:

- ``per_stuk``: prijs x aantal binnenste stuks (colli x stuks per colli, en bij een
  stuks-inhoud ook x inhoud per stuk: 1 doos van 1x90 st = 90 eieren).
- ``per_kg``: prijs x het totale gewicht, en alleen als de inhoud in massa staat.
- ``per_colli``: prijs x aantal geleverde dozen of zakken (Roomboter 82,88 per doos).
- ``regel_totaal``: de prijs IS het bedrag.
- **gewogen** (fruit en groente): geen enkele interpretatie klopt, maar bedrag gedeeld door
  de kiloprijs geeft een gewicht dat dicht bij het nominale gewicht ligt. 11 kg citroenen op
  een krat van 2 x 6 kg is dan groen, met dat gewicht als netto-suggestie; 11 kg op een krat
  van 6 kg niet, want dan is niet het gewicht maar de lezing mis.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from recipes.services.recipe_import.units import to_grams

# Eén cent verschil is uitlegbaar (ADR-0006), twee cent is een fout.
TOLERANTIE = Decimal("0.01")
# Hoeveel een gewogen partij van het nominale gewicht mag afwijken voordat we het niet meer
# "gewogen" maar "verkeerd gelezen" noemen. Gekozen grens, geen meting.
GEWOGEN_MARGE = Decimal("0.25")
_STUKS_EENHEDEN = frozenset({"st", "stk", "stuk", "stuks"})


class RegelStatus:
    """Uitkomst per regel. ``ONBEKEND`` is niet groen en niet rood: er valt niets te rekenen."""

    GROEN = "groen"
    ROOD = "rood"
    ONBEKEND = "onbekend"


class BonStatus:
    """Uitkomst per bon, in de volgorde waarin het scherm hem moet melden."""

    ROND = "rond"
    ROOD = "rood"
    SOM_WIJKT_AF = "som_wijkt_af"
    GEEN_TOTAAL = "geen_totaal"
    GEEN_PRIJZEN = "geen_prijzen"


@dataclass(frozen=True)
class RegelInvoer:
    """Wat er van één bonregel gelezen is; bewust geen model, zodat dit puur blijft."""

    ruwe_naam: str = ""
    hoeveelheid: Decimal | None = None
    eenheid: str = ""
    stuks_per_colli: Decimal | None = None
    inhoud_per_stuk: Decimal | None = None
    inhoud_eenheid: str = ""
    prijs: Decimal | None = None
    prijs_soort: str = ""
    bedrag: Decimal | None = None
    regel_soort: str = "product"


@dataclass(frozen=True)
class RegelControle:
    """De uitslag van één regel.

    ``prijs_soort`` is de soort die volgens de rekensom klopt; die kan afwijken van wat het
    model las (dan is de lezing gecorrigeerd). ``toelichting`` is een code voor het scherm,
    geen zin, zodat de tekst bij de UI hoort en niet in de service staat.
    """

    status: str
    prijs_soort: str = ""
    netto_suggestie_g: Decimal | None = None
    toelichting: str = ""

    @property
    def rood(self) -> bool:
        return self.status == RegelStatus.ROOD


@dataclass(frozen=True)
class BonControle:
    """De uitslag van de hele bon: de som van de regels tegen het totaal onderaan."""

    status: str
    som: Decimal
    totaalbedrag: Decimal | None = None
    verschil: Decimal | None = None
    aantal_rood: int = 0
    aantal_onbekend: int = 0
    regels: tuple[RegelControle, ...] = ()

    @property
    def rond(self) -> bool:
        return self.status == BonStatus.ROND


def _stuks_inhoud(regel: RegelInvoer) -> Decimal:
    """Het aantal binnenste stuks per colli-stuk; een stuks-inhoud telt mee, massa niet."""
    if regel.inhoud_eenheid.strip().lower() in _STUKS_EENHEDEN and regel.inhoud_per_stuk:
        return regel.inhoud_per_stuk
    return Decimal("1")


def _aantal_stuks(regel: RegelInvoer) -> Decimal | None:
    """Aantal binnenste stuks: colli x stuks per colli x een eventuele stuks-inhoud."""
    if regel.hoeveelheid is None:
        return None
    per_colli = regel.stuks_per_colli if regel.stuks_per_colli else Decimal("1")
    return regel.hoeveelheid * per_colli * _stuks_inhoud(regel)


def totaal_gewicht_kg(regel: RegelInvoer) -> Decimal | None:
    """Het totale gewicht van de regel in kilo's, of ``None`` als het niet weegbaar is.

    Twee bronnen, in deze volgorde (zelfde gedachte als ``massabalans._regel_grammen``):

    1. de inhoud per stuk: aantal colli x stuks per colli x inhoud (2 zak van 1x25 kg = 50 kg);
    2. anders de **aantal-kolom zelf**, als die in een massa-eenheid staat. Landgoud factureert
       zo: "400 kg | Bio consumptie Lennox bloem in 16 x 25 kg zak | 1,45 | 580,00". Dan is het
       aantal al het gewicht en zou er niets te controleren zijn.

    Nooit beide vermenigvuldigen: 400 kg x 16 x 25 kg zou een onzin-gewicht geven.
    """
    if regel.hoeveelheid is None:
        return None
    if regel.inhoud_per_stuk:
        grammen = to_grams(regel.inhoud_per_stuk, regel.inhoud_eenheid).grams
        if grammen is not None:
            per_colli = regel.stuks_per_colli if regel.stuks_per_colli else Decimal("1")
            return regel.hoeveelheid * per_colli * grammen / Decimal("1000")
    eenheid = regel.eenheid.strip()
    if not eenheid:
        # Nooit ``to_grams("")``: dat valt terug op grammen en zou een stuks-regel stil een
        # gewicht geven (zelfde valkuil als in ``leveringsregel_edit.bereken_netto``).
        return None
    eigen = to_grams(regel.hoeveelheid, eenheid).grams
    return None if eigen is None else eigen / Decimal("1000")


def _interpretaties(regel: RegelInvoer, prijs: Decimal) -> dict[str, Decimal]:
    """Per prijs-soort het bedrag dat er dan uit zou moeten komen (alleen wat rekenbaar is)."""
    uit: dict[str, Decimal] = {"regel_totaal": prijs}
    stuks = _aantal_stuks(regel)
    if stuks is not None:
        uit["per_stuk"] = prijs * stuks
    if regel.hoeveelheid is not None:
        uit["per_colli"] = prijs * regel.hoeveelheid
    kilos = totaal_gewicht_kg(regel)
    if kilos is not None:
        uit["per_kg"] = prijs * kilos
    return uit


def bedrag_volgens_soort(regel: RegelInvoer) -> Decimal | None:
    """Het regelbedrag volgens prijs en prijs-soort, of ``None`` als dat niet te rekenen is."""
    if regel.prijs is None:
        return None
    return _interpretaties(regel, regel.prijs).get(regel.prijs_soort)


def passende_soorten(regel: RegelInvoer) -> set[str]:
    """De prijs-soorten waarvan de rekensom op het bedrag van deze regel uitkomt.

    Meerdere soorten kunnen tegelijk passen: bij ``stuks_per_colli = 1`` en een massa-inhoud
    geven "per stuk" en "per colli" hetzelfde getal, en bij een aantal van 1 doet
    "regeltotaal" ook mee. Leeg als er geen prijs of geen bedrag is, of als niets past.

    De eval-set gebruikt dit om eerlijk te scoren: een lezing die net zo goed rondrekent als
    de waarheid is geen leesfout, ook al staat er een andere naam bij de soort.
    """
    if regel.prijs is None or regel.bedrag is None or regel.prijs < 0 or regel.bedrag < 0:
        return set()
    return {
        soort
        for soort, uitkomst in _interpretaties(regel, regel.prijs).items()
        if abs(uitkomst - regel.bedrag) <= TOLERANTIE
    }


def _gewogen(regel: RegelInvoer, prijs: Decimal, bedrag: Decimal) -> RegelControle | None:
    """Fruit en groente op gewicht: bedrag / kiloprijs moet dicht bij het nominale gewicht liggen."""
    nominaal = totaal_gewicht_kg(regel)
    if nominaal is None or nominaal <= 0 or prijs <= 0:
        return None
    gewogen_kg = bedrag / prijs
    if abs(gewogen_kg - nominaal) > nominaal * GEWOGEN_MARGE:
        return None
    return RegelControle(
        status=RegelStatus.GROEN,
        prijs_soort="per_kg",
        netto_suggestie_g=(gewogen_kg * Decimal("1000")).quantize(Decimal("0.001")),
        toelichting="gewogen",
    )


def controleer_regel(regel: RegelInvoer) -> RegelControle:
    """Klopt deze regel? Groen (met de soort die klopt), rood, of onbekend.

    Waarheids-contract:
    - geen prijs of geen bedrag -> ``ONBEKEND``: er valt niets te controleren, en dat is
      geen goedkeuring;
    - een negatieve prijs of een negatief bedrag -> ``ONBEKEND`` (een creditregel is geen
      pakbonregel; nooit stil groen);
    - klopt de gelezen soort, dan blijft die staan;
    - klopt precies één andere soort, dan is die de uitkomst: de lezing wordt gecorrigeerd;
    - kloppen er meerdere en zit de gelezen soort daarbij, dan blijft die staan;
    - kloppen er meerdere terwijl de gelezen soort er NIET bij zit, dan klopt het bedrag wel
      maar het label aantoonbaar niet. De regel is dan groen (het geld klopt) met een **lege**
      soort en toelichting ``soort_onzeker``: we kunnen niet kiezen tussen de passende
      lezingen, maar de foute laten staan zou erger zijn. Die zou namelijk als ijkpunt in het
      prijsgeheugen belanden, waarna de afwijkingswaarschuwing voor dat product nooit meer
      afgaat omdat de soorten niet matchen;
    - klopt er geen enkele, maar past het gewicht van een gewogen partij, dan groen met
      ``per_kg`` en het gewogen gewicht als netto-suggestie;
    - anders ``ROOD``.
    """
    if regel.prijs is None:
        return RegelControle(status=RegelStatus.ONBEKEND, toelichting="geen_prijs")
    if regel.bedrag is None:
        return RegelControle(status=RegelStatus.ONBEKEND, toelichting="geen_bedrag")
    if regel.prijs < 0 or regel.bedrag < 0:
        return RegelControle(status=RegelStatus.ONBEKEND, toelichting="negatief")

    passend = sorted(passende_soorten(regel))
    if regel.prijs_soort in passend:
        return RegelControle(
            status=RegelStatus.GROEN, prijs_soort=regel.prijs_soort, toelichting="klopt"
        )
    if len(passend) == 1:
        return RegelControle(
            status=RegelStatus.GROEN, prijs_soort=passend[0], toelichting="soort_gecorrigeerd"
        )
    if len(passend) > 1:
        # Meerdere lezingen kloppen en de gelezene zit er niet bij: het bedrag klopt, het
        # label niet. Niets beweren is hier beter dan een fout label laten staan.
        return RegelControle(status=RegelStatus.GROEN, prijs_soort="", toelichting="soort_onzeker")
    gewogen = _gewogen(regel, regel.prijs, regel.bedrag)
    if gewogen is not None:
        return gewogen
    return RegelControle(status=RegelStatus.ROOD, toelichting="klopt_niet")


def telt_mee_in_de_som(regel: RegelInvoer) -> bool:
    """Emballage staat buiten het bontotaal (BD-Totaal drukt "ex btw en emballage")."""
    return regel.regel_soort != "emballage"


def controleer_bon(
    regels: Sequence[RegelInvoer], totaalbedrag: Decimal | None = None
) -> BonControle:
    """Leg de som van de regels naast het totaal onderaan de bon.

    Waarheids-contract: de som telt de bedragen van alle regels die meetellen (emballage
    niet), en alleen bedragen die er echt staan. Is er geen enkele prijs, dan zegt de bon
    dat (``GEEN_PRIJZEN``) in plaats van "rond": een bon zonder prijzen rekent niet rond,
    er is niets om te controleren. Rode regels wegen zwaarder dan het totaal, en een bon
    zonder totaal is oranje, nooit groen.
    """
    uitslagen = tuple(controleer_regel(regel) for regel in regels)
    som = sum(
        (r.bedrag for r in regels if r.bedrag is not None and telt_mee_in_de_som(r)),
        Decimal("0"),
    )
    aantal_rood = sum(1 for u in uitslagen if u.status == RegelStatus.ROOD)
    aantal_onbekend = sum(1 for u in uitslagen if u.status == RegelStatus.ONBEKEND)
    verschil = None if totaalbedrag is None else som - totaalbedrag

    if not any(r.prijs is not None for r in regels):
        status = BonStatus.GEEN_PRIJZEN
    elif aantal_rood:
        status = BonStatus.ROOD
    elif totaalbedrag is None:
        status = BonStatus.GEEN_TOTAAL
    elif verschil is not None and abs(verschil) <= TOLERANTIE:
        status = BonStatus.ROND
    else:
        status = BonStatus.SOM_WIJKT_AF

    return BonControle(
        status=status,
        som=som,
        totaalbedrag=totaalbedrag,
        verschil=verschil,
        aantal_rood=aantal_rood,
        aantal_onbekend=aantal_onbekend,
        regels=uitslagen,
    )

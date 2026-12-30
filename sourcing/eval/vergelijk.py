"""Vergelijker van de eval-set: wat het model las tegen de geverifieerde waarheid.

Pure functies: geen model-call, geen netwerk, geen database. De meting moet herhaalbaar
zijn en in een test kunnen draaien, want dit is de lat waar de beeldvoorbewerking, de
prompt en de modelkeuze tegen gemeten worden.

Waarheid komt uit ``waarheid.json`` (dicts, zoals van de foto getranscribeerd); de gelezen
kant is wat de app ervan maakt (``PakbonRegel``-objecten na ``normaliseer_regel``), zodat de
meting de app-weg volgt en niet een eigen parser. Een veld dat de lezing nog niet kent
(``bedrag`` vóór COMMIT_4a) komt als ``None`` binnen en telt dus als fout: precies wat de
nulmeting moet laten zien.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from itertools import zip_longest
from typing import Any

from sourcing.services.pakbon_controle import RegelInvoer, passende_soorten
from sourcing.services.pakbon_normalize import canonieke_sleutel

# Velden in leesrichting van de bon; de tabel volgt deze volgorde.
VELDEN: tuple[str, ...] = (
    "ruwe_naam",
    "hoeveelheid",
    "eenheid",
    "stuks_per_colli",
    "inhoud_per_stuk",
    "inhoud_eenheid",
    "prijs",
    "prijs_soort",
    "bedrag",
    "regel_soort",
)
_GETAL_VELDEN = frozenset({"hoeveelheid", "stuks_per_colli", "inhoud_per_stuk", "prijs", "bedrag"})
# Enkelvoud en meervoud van een colli-eenheid zijn dezelfde eenheid: de ene bon drukt
# "Zakken", de andere "zak". Dat is geen leesfout, dus telt het als gelijk.
_EENHEID_GELIJK: dict[str, str] = {
    "zakken": "zak",
    "dozen": "doos",
    "kratten": "krat",
    "emmers": "emmer",
    "flessen": "fles",
    "pakken": "pak",
    "stuk": "stuks",
    "st": "stuks",
    "stks": "stuks",
}
# Een getal is goed als het tot op de duizendste klopt (0,001): centen exact, geen
# afrondingsruis uit de float-kant van de AI-respons.
TOLERANTIE = Decimal("0.001")


@dataclass(frozen=True)
class RegelScore:
    """De uitslag van één bonregel: welke velden fout waren, met waarheid en lezing."""

    index: int
    naam: str
    fouten: dict[str, tuple[str, str]]
    verschoven: bool = False

    @property
    def goed(self) -> bool:
        return not self.fouten


@dataclass(frozen=True)
class BonScore:
    """De uitslag van één bon: per regel de velden, plus regels te veel of te weinig."""

    bon_id: int
    gelezen: bool
    regels: list[RegelScore]
    ontbrekende_regels: int = 0
    extra_regels: int = 0

    @property
    def velden_fout(self) -> int:
        return sum(len(regel.fouten) for regel in self.regels)

    @property
    def velden_totaal(self) -> int:
        return len(self.regels) * len(VELDEN)

    @property
    def rond(self) -> bool:
        """Bon helemaal goed: elke regel goed en geen regel te veel of te weinig."""
        return (
            self.gelezen
            and not self.ontbrekende_regels
            and not self.extra_regels
            and all(regel.goed for regel in self.regels)
        )


def _getal(waarde: Any) -> Decimal | None:
    """Een waarde als Decimal, of ``None`` als er geen getal in zit (nooit een gok)."""
    if waarde is None or isinstance(waarde, bool):
        return None
    try:
        return Decimal(str(waarde))
    except (InvalidOperation, ValueError):
        return None


def _tekst(waarde: Any) -> str:
    """Tekstvergelijking is ongevoelig voor kapitalen en witruimte; ``None`` = leeg."""
    return "" if waarde is None else str(waarde).strip().lower()


def _eenheid(waarde: Any) -> str:
    """Een colli-eenheid in één vorm, zodat enkelvoud en meervoud gelijk zijn."""
    tekst = _tekst(waarde)
    return _EENHEID_GELIJK.get(tekst, tekst)


def _veld_gelijk(veld: str, waarheid: Any, gelezen: Any) -> bool:
    """Is dit veld goed gelezen? Getallen op 0,001, namen canoniek, de rest exact-na-normalisatie."""
    if veld == "ruwe_naam":
        return canonieke_sleutel(str(waarheid or "")) == canonieke_sleutel(str(gelezen or ""))
    if veld in _GETAL_VELDEN:
        a, b = _getal(waarheid), _getal(gelezen)
        if a is None or b is None:
            return a is None and b is None
        return abs(a - b) <= TOLERANTIE
    if veld in ("eenheid", "inhoud_eenheid"):
        return _eenheid(waarheid) == _eenheid(gelezen)
    return _tekst(waarheid) == _tekst(gelezen)


def _weergave(waarde: Any) -> str:
    return "leeg" if waarde is None or waarde == "" else str(waarde)


def _naam_goed(waarheid: dict[str, Any], gelezen: Any) -> bool:
    """Naam goed als hij tussen de productnaam en de gedrukte omschrijving in zit.

    Leveranciersbonnen kappen de omschrijving af op de kolombreedte: op het papier staat
    "Verwerkingsappel (De Merkens", waar het product "Verwerkingsappel" is. Een lezer mag die
    regel voluit overnemen of ergens afkappen; beide zijn een goede lezing van hetzelfde
    product. Daarom geldt: de gelezen naam is goed als zijn canonieke sleutel begint met die
    van ``ruwe_naam`` (de productnaam, het minimum) en zelf een begin is van die van
    ``naam_gedrukt`` (wat er letterlijk staat, het maximum).

    De regel is streng waar het moet: korter dan de productnaam is fout ("Rietsuiker" waar
    "Rietsuiker Light" staat), en tekst uit een andere kolom erbij plakken ook (de merknaam
    "Valencia" achter "Sinaasappel schilsch"), want dat levert een andere alias op.
    """
    naam = str(waarheid.get("ruwe_naam") or "")
    if _veld_gelijk("ruwe_naam", naam, gelezen):
        return True
    gedrukt = str(waarheid.get("naam_gedrukt") or "")
    if not gedrukt:
        return False
    sleutel = canonieke_sleutel(str(gelezen or ""))
    minimum, maximum = canonieke_sleutel(naam), canonieke_sleutel(gedrukt)
    if not sleutel or not minimum or not maximum:
        return False
    return sleutel.startswith(minimum) and maximum.startswith(sleutel)


def _soort_rekent_ook_rond(waarheid: dict[str, Any], gelezen_soort: Any) -> bool:
    """Komt de gelezen prijs-soort op hetzelfde bedrag uit als die van de waarheid?

    Bij ``stuks_per_colli = 1`` en een massa-inhoud geven "per stuk" en "per colli" hetzelfde
    getal, en bij een aantal van 1 doet "regeltotaal" ook mee. Zo'n lezing rekent net zo goed
    rond als de waarheid en is dus geen leesfout: de eval meet of de bon klopt, niet of het
    label toevallig hetzelfde heet.
    """
    soort = _tekst(gelezen_soort)
    if not soort:
        return False
    invoer = RegelInvoer(
        hoeveelheid=_getal(waarheid.get("hoeveelheid")),
        eenheid=str(waarheid.get("eenheid") or ""),
        stuks_per_colli=_getal(waarheid.get("stuks_per_colli")),
        inhoud_per_stuk=_getal(waarheid.get("inhoud_per_stuk")),
        inhoud_eenheid=str(waarheid.get("inhoud_eenheid") or ""),
        prijs=_getal(waarheid.get("prijs")),
        bedrag=_getal(waarheid.get("bedrag")),
    )
    passend = passende_soorten(invoer)
    if soort not in passend:
        return False
    waarheid_soort = _tekst(waarheid.get("prijs_soort"))
    if waarheid_soort in passend:
        return True
    # De waarheid zegt "niet vast te stellen" (bijvoorbeeld een regel van 0,00). Dan is elke
    # lezing die tóch rondrekent goed: er valt niets te kiezen op het papier.
    return waarheid_soort == ""


def naar_invoer_uit_waarheid(regel: dict[str, Any]) -> RegelInvoer:
    """Een waarheid-regel als invoer voor de rekencontrole (zelfcontrole van de eval-set)."""
    return RegelInvoer(
        ruwe_naam=str(regel.get("ruwe_naam") or ""),
        hoeveelheid=_getal(regel.get("hoeveelheid")),
        eenheid=str(regel.get("eenheid") or ""),
        stuks_per_colli=_getal(regel.get("stuks_per_colli")),
        inhoud_per_stuk=_getal(regel.get("inhoud_per_stuk")),
        inhoud_eenheid=str(regel.get("inhoud_eenheid") or ""),
        prijs=_getal(regel.get("prijs")),
        prijs_soort=str(regel.get("prijs_soort") or ""),
        bedrag=_getal(regel.get("bedrag")),
        regel_soort=str(regel.get("regel_soort") or "product"),
    )


def _vergelijk_regel(index: int, waarheid: dict[str, Any], gelezen: Any) -> RegelScore:
    """Vergelijk één regel veld voor veld; een veld dat de lezing niet kent is fout."""
    fouten: dict[str, tuple[str, str]] = {}
    for veld in VELDEN:
        verwacht = waarheid.get(veld)
        gevonden = getattr(gelezen, veld, None)
        if _veld_gelijk(veld, verwacht, gevonden):
            continue
        if veld == "ruwe_naam" and _naam_goed(waarheid, gevonden):
            continue
        if veld == "prijs_soort" and _soort_rekent_ook_rond(waarheid, gevonden):
            continue
        fouten[veld] = (_weergave(verwacht), _weergave(gevonden))
    return RegelScore(index=index, naam=str(waarheid.get("ruwe_naam") or ""), fouten=fouten)


def _naam_elders(gelezen: Any, waarheid_regels: Sequence[dict[str, Any]], index: int) -> bool:
    """Staat de gelezen naam op een ándere plek in de waarheid? Dan is de bon verschoven."""
    sleutel = canonieke_sleutel(str(getattr(gelezen, "ruwe_naam", "") or ""))
    if not sleutel:
        return False
    for i, regel in enumerate(waarheid_regels):
        if i != index and canonieke_sleutel(str(regel.get("ruwe_naam") or "")) == sleutel:
            return True
    return False


def vergelijk_bon(bon: dict[str, Any], gelezen_regels: Sequence[Any] | None) -> BonScore:
    """Scoor één bon. ``gelezen_regels=None`` betekent: geen antwoord, bon niet gelezen.

    Regels worden op volgorde vergeleken (positie i tegen positie i) en de naam telt als
    gewoon veld mee. Zo levert een verschoven bon een fout per verschoven veld in plaats van
    één stille afwijking; staat de gelezen naam elders in de waarheid, dan wordt de regel
    ook als ``verschoven`` gemarkeerd.
    """
    bon_id = int(bon.get("bon_id") or 0)
    if gelezen_regels is None:
        return BonScore(bon_id=bon_id, gelezen=False, regels=[])
    waarheid_regels: list[dict[str, Any]] = list(bon.get("regels") or [])
    scores: list[RegelScore] = []
    ontbrekend = 0
    extra = 0
    for index, (verwacht, gevonden) in enumerate(zip_longest(waarheid_regels, gelezen_regels)):
        if verwacht is None:
            extra += 1
            continue
        if gevonden is None:
            ontbrekend += 1
            scores.append(_vergelijk_regel(index, verwacht, None))
            continue
        score = _vergelijk_regel(index, verwacht, gevonden)
        if "ruwe_naam" in score.fouten and _naam_elders(gevonden, waarheid_regels, index):
            score = RegelScore(score.index, score.naam, score.fouten, verschoven=True)
        scores.append(score)
    return BonScore(
        bon_id=bon_id,
        gelezen=True,
        regels=scores,
        ontbrekende_regels=ontbrekend,
        extra_regels=extra,
    )


def veld_totalen(scores: Sequence[BonScore]) -> dict[str, tuple[int, int]]:
    """Per veld: (goed, totaal) over alle gescoorde regels van alle bonnen."""
    totalen: dict[str, tuple[int, int]] = {}
    for veld in VELDEN:
        goed = sum(1 for bon in scores for regel in bon.regels if veld not in regel.fouten)
        totaal = sum(len(bon.regels) for bon in scores)
        totalen[veld] = (goed, totaal)
    return totalen


def tabel_regels(scores: Sequence[BonScore]) -> list[str]:
    """De score als platte tekstregels (pure functie, zodat het command alleen print)."""
    uit: list[str] = ["Per bon:"]
    for bon in scores:
        if not bon.gelezen:
            uit.append(f"  bon {bon.bon_id}: niet gelezen (geen of ongeldig antwoord)")
            continue
        goed = sum(1 for regel in bon.regels if regel.goed)
        staart = ""
        if bon.ontbrekende_regels:
            staart += f", {bon.ontbrekende_regels} regel(s) niet gelezen"
        if bon.extra_regels:
            staart += f", {bon.extra_regels} regel(s) te veel"
        uit.append(
            f"  bon {bon.bon_id}: {goed}/{len(bon.regels)} regels helemaal goed, "
            f"{bon.velden_fout}/{bon.velden_totaal} velden fout{staart}"
        )
        for regel in bon.regels:
            if regel.goed:
                continue
            detail = ", ".join(
                f"{veld}: waarheid {verwacht} / gelezen {gevonden}"
                for veld, (verwacht, gevonden) in regel.fouten.items()
            )
            merk = " [verschoven]" if regel.verschoven else ""
            uit.append(f"    regel {regel.index + 1} {regel.naam}{merk}: {detail}")
    uit.append("Per veld:")
    for veld, (goed, totaal) in veld_totalen(scores).items():
        uit.append(f"  {veld:<18} {goed}/{totaal}")
    bonnen_rond = sum(1 for bon in scores if bon.rond)
    uit.append(f"Totaal: {bonnen_rond}/{len(scores)} bonnen helemaal goed")
    return uit

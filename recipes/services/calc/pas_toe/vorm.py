"""De vorm van een recept en de gesloten lijst wijzigingen (ADR-0028, plan P1 en P4).

Een vorm bewaart per regel en per koppel één getal: in een deeg met meel (rekenwijze ``pct``) het
percentage van het meel, in een deeg zonder meel (``gram``) het gewicht. Een basisdeeg als rest
heeft geen getal. Daarnaast de batch (``batch_g``), het stuk (``final_weight``, tot R16 een eigen
getal), het aantal, het verlies (``None`` = volgt de standaard van de bakkerij) en per batch.

``pas_toe(vorm, wijziging)`` geeft een nieuwe vorm of ``Geweigerd``; de vorm zelf verandert nooit.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from recipes.services.calc.verlies import verliesfactor as _verliesfactor

# Het regel-id uit de database, of ("nieuw", n) voor een regel die nog niet bestaat.
Sleutel = int | tuple[str, int]
Eenheid = Literal["gram", "pct"]


@dataclass(frozen=True)
class RegelVorm:
    """Eén ingrediëntregel: één getal (percentage of gewicht, volgens de rekenwijze)."""

    sleutel: Sleutel
    ingredient_id: int
    getal: Decimal | None
    is_flour: bool
    is_weekwater: bool = False
    volgorde: int = 0
    # Een oud vast gewicht in een procentdeeg (alleen gram opgeslagen): ``getal`` is dan grammen.
    # ``pas_toe`` maakt er eerst een percentage van (K1, ``som.normaliseer``).
    vast: bool = False


@dataclass(frozen=True)
class KoppelVorm:
    """Eén koppeling met een subrecept; ``getal`` is leeg bij een basisdeeg als rest."""

    sleutel: Sleutel
    kind_id: int
    rol: str
    rekenwijze: str
    getal: Decimal | None
    hoofd: bool = False
    volgorde: int = 0
    ouders: int = 1


@dataclass(frozen=True)
class BasisdeegInfo:
    """Het basisdeeg van een variant: hoeveel meel er per gram deeg in zit (leeg = geen meel)."""

    kind_id: int
    meel_per_gram: Decimal | None


@dataclass(frozen=True)
class Vorm:
    recept_id: int
    tenant_id: int
    rekenwijze: str
    regels: tuple[RegelVorm, ...]
    koppels: tuple[KoppelVorm, ...]
    batch_g: Decimal | None
    stuk: Decimal | None
    aantal: int
    productieverlies: Decimal | None
    bakverlies: Decimal | None
    standaardverlies: tuple[Decimal, Decimal]
    per_batch: bool
    basisdeeg: BasisdeegInfo | None = None
    # De vormen van subrecepten met één ouder (``vorm_van(..., met_kinderen=True)``, V-kindregel).
    kinderen: tuple[Vorm, ...] = ()

    def verlies(self) -> tuple[Decimal, Decimal]:
        """Het verlies waarmee gerekend wordt: eigen, anders de standaard van de bakkerij."""
        productie, bak = self.standaardverlies
        return (
            productie if self.productieverlies is None else self.productieverlies,
            bak if self.bakverlies is None else self.bakverlies,
        )

    def verliesfactor(self) -> Decimal:
        productie, bak = self.verlies()
        return _verliesfactor(productie, bak)


# --- de wijzigingen (gesloten lijst, P4) ---


@dataclass(frozen=True)
class ZetRegel:
    sleutel: Sleutel
    eenheid: Eenheid
    waarde: Decimal
    # Getypt bij N keer het recept (gedeeld door N): de gram op 0,0001 g bewaren, niet op 0,01 g
    # (productowner 9 dec, VOOR_PO 15). Bij 1x altijd False: daar blijft alles zoals het was.
    fijn: bool = False


@dataclass(frozen=True)
class NieuweRegel:
    ingredient_id: int
    eenheid: Eenheid
    waarde: Decimal
    is_flour: bool = False
    is_weekwater: bool = False
    fijn: bool = False


@dataclass(frozen=True)
class VerwijderRegel:
    sleutel: Sleutel


@dataclass(frozen=True)
class ZetKoppel:
    sleutel: Sleutel
    eenheid: Eenheid
    waarde: Decimal
    # Getypt bij N keer het recept (gedeeld door N): de gram op 0,0001 g bewaren, niet op 0,01 g
    # (productowner 9 dec, VOOR_PO 15). Bij 1x altijd False: daar blijft alles zoals het was.
    fijn: bool = False


@dataclass(frozen=True)
class KindInfo:
    """Wat een tak over een nieuw subrecept moet weten (``lezen.kind_info``)."""

    recept_id: int
    tenant_id: int
    naam: str
    variant_van: str | None
    nakomelingen: frozenset[int]
    # Meel per gram deeg, alleen gelezen voor een basisdeeg (``kind_info(..., met_meel=True)``).
    meel_per_gram: Decimal | None = None
    # In hoeveel andere recepten het al zit: een nieuw koppel is dan gedeeld (koude blik f87a5ff34
    # L1), net als een bestaand koppel (``KoppelVorm.ouders``).
    ouders: int = 0


@dataclass(frozen=True)
class NieuwKoppel:
    kind_id: int
    rol: str
    eenheid: Eenheid
    waarde: Decimal
    kind: KindInfo | None = None
    # Koppel aan bestaand deeg (R13a): de regels en koppels die weggaan, uit ``plan_koppelen``.
    weg: frozenset[Sleutel] = frozenset()
    fijn: bool = False


@dataclass(frozen=True)
class VerwijderKoppel:
    sleutel: Sleutel


@dataclass(frozen=True)
class ZetKindregel:
    """Een regel van een subrecept met één ouder, gewijzigd in de ouder (V-kindregel)."""

    kind_id: int
    sleutel: Sleutel
    eenheid: Eenheid
    waarde: Decimal
    # Getypt bij N keer het recept (gedeeld door N): de gram op 0,0001 g bewaren, niet op 0,01 g
    # (productowner 9 dec, VOOR_PO 15). Bij 1x altijd False: daar blijft alles zoals het was.
    fijn: bool = False


@dataclass(frozen=True)
class NieuweKindregel:
    """Een regel erbij in een subrecept met één ouder, getypt in de ouder (V-kindregel, O3a)."""

    kind_id: int
    ingredient_id: int
    eenheid: Eenheid
    waarde: Decimal
    is_flour: bool = False
    fijn: bool = False


@dataclass(frozen=True)
class VerwijderKindregel:
    """Een regel weg uit een subrecept met één ouder, vanuit de ouder (V-kindregel, O3a)."""

    kind_id: int
    sleutel: Sleutel


@dataclass(frozen=True)
class ZetAantal:
    aantal: int


@dataclass(frozen=True)
class ZetVerlies:
    """``None`` = volgt de standaard van de bakkerij."""

    productie: Decimal | None
    bak: Decimal | None


@dataclass(frozen=True)
class ZetBatch:
    gram: Decimal


@dataclass(frozen=True)
class ZetBasisdeeg:
    """Het gewicht in het basisdeegveld van een variant: het basisdeeg wordt dat gewicht; elke
    eigen regel en elk eigen subrecept houdt zijn gewicht (V-variant-basisdeeg, besluit productowner
    10 dec 2026, "2a"; koude blik 11 dec 2026, H1)."""

    gram: Decimal


@dataclass(frozen=True)
class ZetStandaardbatch:
    """Terug naar de batch van aantal x stuk x verlies."""


@dataclass(frozen=True)
class ZetPerBatch:
    aan: bool


@dataclass(frozen=True)
class ZetWeekwater:
    """Weekwater aan of uit op een regel (rekent niet: alleen de hydratatie telt hem anders);
    ``kind_id``: een regel van dat subrecept met één ouder (plan oude invoer weg, O1)."""

    sleutel: Sleutel
    aan: bool
    kind_id: int | None = None


@dataclass(frozen=True)
class ZetVolgorde:
    """Een regel naar plek ``positie`` (vanaf 0) tussen de regels (slepen; rekent niet);
    ``kind_id`` zoals bij ``ZetWeekwater``."""

    sleutel: Sleutel
    positie: int
    kind_id: int | None = None


@dataclass(frozen=True)
class ZetIngredient:
    """Een ander ingrediënt op een regel (de bakker kiest het in de regel; O2a). Het getal blijft
    staan; meel volgt de categorie van het nieuwe ingrediënt. ``kind_id`` zoals ``ZetWeekwater``."""

    sleutel: Sleutel
    ingredient_id: int
    is_flour: bool
    kind_id: int | None = None


@dataclass(frozen=True)
class ZetVorm:
    """Herstel van een snapshot: zet deze vorm (R6g)."""

    vorm: Vorm


Wijziging = (
    ZetRegel
    | NieuweRegel
    | VerwijderRegel
    | ZetKoppel
    | NieuwKoppel
    | VerwijderKoppel
    | ZetKindregel
    | NieuweKindregel
    | VerwijderKindregel
    | ZetAantal
    | ZetVerlies
    | ZetBatch
    | ZetBasisdeeg
    | ZetStandaardbatch
    | ZetPerBatch
    | ZetWeekwater
    | ZetVolgorde
    | ZetIngredient
    | ZetVorm
)
WIJZIGINGEN: tuple[type, ...] = Wijziging.__args__


@dataclass(frozen=True)
class Geweigerd:
    """De enige fout van een tak: de regel-code en de melding voor de bakker."""

    code: str
    melding: str

    def wacht_op_meel(self) -> bool:
        """Weigert de tak alleen omdat er (nog) geen meel is? Dan geldt de weigering voor de
        eindstand van een reeks, niet voor een tussenstand (``pas_toe_reeks``)."""
        return self.melding == MEEL_NODIG

    def wacht_tot_eind(self) -> bool:
        """Weigert de tak alleen om iets wat later in dezelfde lijst kan komen: meel, of de batch
        die per batch nodig heeft (bakkersproef hertest 10 dec 2026, rood 4: per batch vóór de
        batch blokkeerde de hele lijst)? Dan geldt de weigering voor de eindstand."""
        return self.melding in (MEEL_NODIG, BATCH_NODIG)


# G1, V-meelregel, V-sub: gewicht in een procentdeeg zonder meel.
MEEL_NODIG = "Een deeg met percentages heeft meel nodig."
# V-batch: per batch zonder batch.
BATCH_NODIG = "Per batch vraagt een batch in grammen."

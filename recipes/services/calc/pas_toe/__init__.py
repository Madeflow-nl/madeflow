"""``pas_toe(vorm, wijziging) -> Vorm``: de enige opslagregel (ADR-0028, plan P4).

Een tak = één regel uit de regeltabel (``regeltabel.REGELTABEL``), met de regel-code in de
docstring en een test met de code in de naam. De takken zijn zuivere functies op de vorm; de
schrijver (``calc/schrijf.py``) zet de nieuwe vorm daarna in de database.
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

from recipes.constants import Rekenwijze
from recipes.services.calc.pas_toe import batch, herstel, kenmerk, som, stuk, subrecept, variant
from recipes.services.calc.pas_toe.vorm import (
    WIJZIGINGEN,
    Geweigerd,
    NieuweKindregel,
    NieuweRegel,
    NieuwKoppel,
    RegelVorm,
    Sleutel,
    VerwijderKindregel,
    VerwijderKoppel,
    VerwijderRegel,
    Vorm,
    Wijziging,
    ZetAantal,
    ZetBasisdeeg,
    ZetBatch,
    ZetIngredient,
    ZetKindregel,
    ZetKoppel,
    ZetPerBatch,
    ZetRegel,
    ZetStandaardbatch,
    ZetVerlies,
    ZetVolgorde,
    ZetVorm,
    ZetWeekwater,
)


def nieuwe_sleutel(vorm: Vorm) -> tuple[str, int]:
    """Een tijdelijke sleutel voor een regel of koppel die nog niet in de database staat."""
    sleutels = [r.sleutel for r in vorm.regels] + [k.sleutel for k in vorm.koppels]
    n = sum(1 for s in sleutels if isinstance(s, tuple))
    return ("nieuw", n + 1)


def _leeg_kind(vorm: Vorm, kind_id: int) -> bool:
    """Is subrecept *kind_id* in ``vorm.kinderen`` (nog) leeg: geen regels, koppels of batch?"""
    kind = next((v for v in vorm.kinderen if v.recept_id == kind_id), None)
    return kind is not None and not kind.regels and not kind.koppels and not kind.batch_g


def _koppel(vorm: Vorm, wijziging: Wijziging) -> Vorm | Geweigerd | None:
    """V-sub en V-kindregel; None als de wijziging geen koppel raakt.

    Een leeg subrecept weegt 0 g: een getypt gewicht op zijn koppel verandert niets, het koppel
    volgt de regels die erin komen (besluit 2a, 10 dec 2026). Anders verdeelde de batch dat
    gewicht over de rest (bakkersproef hertest 10 dec, rood 1 en 2: bloem 1000 -> 1072, basisdeeg
    2374 -> 2734)."""
    if isinstance(wijziging, ZetKoppel):
        koppel = next((k for k in vorm.koppels if k.sleutel == wijziging.sleutel), None)
        if koppel is not None and _leeg_kind(vorm, koppel.kind_id):
            return vorm
        return subrecept.zet_koppel(vorm, wijziging)
    if isinstance(wijziging, NieuwKoppel):
        if _leeg_kind(vorm, wijziging.kind_id):
            wijziging = replace(wijziging, waarde=som.NUL)
        return subrecept.nieuw_koppel(vorm, wijziging, nieuwe_sleutel(vorm))
    if isinstance(wijziging, VerwijderKoppel):
        return subrecept.verwijder_koppel(vorm, wijziging)
    if isinstance(wijziging, ZetKindregel | NieuweKindregel | VerwijderKindregel):
        return subrecept.zet_kindregel(vorm, wijziging)
    return None


def _variant(vorm: Vorm, wijziging: Wijziging) -> Vorm | Geweigerd | None:
    """V-variant; None als de wijziging gaat zoals in een procentdeeg (batch, stuk, verlies)."""
    if isinstance(wijziging, ZetPerBatch):
        return variant.weiger_per_batch(vorm, wijziging)
    if isinstance(wijziging, ZetBasisdeeg):
        return variant.zet_basisdeeg(vorm, wijziging)
    if isinstance(wijziging, ZetRegel):
        return variant.zet_regel(
            vorm, wijziging.sleutel, wijziging.eenheid, wijziging.waarde, wijziging.fijn
        )
    if isinstance(wijziging, NieuweRegel):
        nul = RegelVorm(
            sleutel=nieuwe_sleutel(vorm),
            ingredient_id=wijziging.ingredient_id,
            getal=som.NUL,
            is_flour=wijziging.is_flour,
            is_weekwater=wijziging.is_weekwater,
            volgorde=max((r.volgorde for r in vorm.regels), default=-1) + 1,
        )
        return variant.nieuwe_regel(vorm, nul, wijziging.eenheid, wijziging.waarde, wijziging.fijn)
    if isinstance(wijziging, VerwijderRegel):
        return variant.verwijder(vorm, wijziging.sleutel)
    return None


def pas_toe(vorm: Vorm, wijziging: Wijziging) -> Vorm | Geweigerd:
    """Voer *wijziging* uit op *vorm* volgens de regeltabel.

    Een oud vast gewicht in een procentdeeg wordt eerst een percentage (K1, ``som.normaliseer``).

    Raises:
        TypeError: een wijziging buiten de gesloten lijst.
        NotImplementedError: de tak voor deze wijziging bestaat nog niet (R13a).
    """
    if not isinstance(wijziging, WIJZIGINGEN):
        raise TypeError(f"Onbekende wijziging: {type(wijziging).__name__}")
    if isinstance(wijziging, ZetVorm):
        return herstel.zet_vorm(vorm, wijziging)
    # Wat niets rekent (weekwater, volgorde, ingrediënt): in elke rekenwijze, de getallen blijven.
    if isinstance(wijziging, ZetWeekwater):
        return kenmerk.zet_weekwater(vorm, wijziging)
    if isinstance(wijziging, ZetVolgorde):
        return kenmerk.zet_volgorde(vorm, wijziging)
    if isinstance(wijziging, ZetIngredient):
        return kenmerk.zet_ingredient(vorm, wijziging)
    if vorm.basisdeeg is not None:
        vorm = som.normaliseer(replace(vorm, rekenwijze=Rekenwijze.PCT))
        uit = _koppel(vorm, wijziging) or _variant(vorm, wijziging)
        if uit is not None:
            return uit
    elif vorm.rekenwijze not in (Rekenwijze.PCT, Rekenwijze.GRAM):
        return Geweigerd("G1", "Dit deeg is niet eenduidig; zet eerst de rekenwijze vast.")
    else:
        vorm = som.normaliseer(vorm)
        uit = _koppel(vorm, wijziging)
        if uit is not None:
            return uit
    return _stuk_of_batch(vorm, wijziging)


def pas_toe_reeks(vorm: Vorm, wijzigingen: list[Wijziging]) -> Vorm | Geweigerd:
    """Voer een reeks wijzigingen uit; de meelcontrole geldt voor de eindstand (koude blik 9 dec).

    Een stap die alleen weigert omdat er (nog) geen meel is (G1, V-meelregel, V-sub:
    ``Geweigerd.wacht_op_meel``) wacht tot het eind van de reeks en komt dan, in zijn eigen
    volgorde, opnieuw: zo maakt de volgorde van de invoer niet uit (eerst boter, dan meel) en kan
    het enige meel weg als er in dezelfde reeks ander meel bij komt. Wat aan het eind nog weigert,
    weigert voor de eindstand. Een stap die nu al lukt, gaat zoals altijd: de uitkomst van een
    reeks die stap voor stap lukte, verandert niet. Haalt de reeks al het meel weg, dan wacht dat
    weghalen ook tot het eind (``_meelwissel``).
    """
    start = vorm
    weg_meel = _al_het_meel_weg(vorm, wijzigingen)
    wacht: list[Wijziging] = []
    for wijziging in wijzigingen:
        uitkomst = None if wijziging in weg_meel else pas_toe(vorm, wijziging)
        if not isinstance(uitkomst, Vorm):
            if uitkomst is not None and not uitkomst.wacht_op_meel():
                return uitkomst
            wacht.append(wijziging)
            continue
        vorm = uitkomst
    vorm = _meelwissel(start, vorm, weg_meel)
    for wijziging in wacht:
        uitkomst = pas_toe(vorm, wijziging)
        if isinstance(uitkomst, Geweigerd):
            return uitkomst
        vorm = uitkomst
    return vorm


def _meelbasis(vorm: Vorm, zonder: frozenset[Sleutel] = frozenset()) -> Decimal:
    """De som van de meelpercentages van een procentdeeg (meestal 100), zonder *zonder*."""
    vorm = som.normaliseer(vorm)
    return sum(
        (r.getal or som.NUL for r in vorm.regels if r.is_flour and r.sleutel not in zonder),
        som.NUL,
    )


def _al_het_meel_weg(vorm: Vorm, wijzigingen: list[Wijziging]) -> list[VerwijderRegel]:
    """De stappen die samen alle meelregels van een procentdeeg weghalen (anders geen)."""
    if vorm.basisdeeg is not None or vorm.rekenwijze != Rekenwijze.PCT:
        return []
    meel = {r.sleutel for r in vorm.regels if r.is_flour}
    weg = [w for w in wijzigingen if isinstance(w, VerwijderRegel) and w.sleutel in meel]
    return weg if meel and {w.sleutel for w in weg} == meel else []


def _meelwissel(start: Vorm, vorm: Vorm, weg_meel: list[VerwijderRegel]) -> Vorm:
    """Meelwissel (koude blik 9 dec, VOOR_PO punt 12): vervangt de reeks al het meel door
    ander meel met dezelfde meelbasis in % (Tarwebloem 100 % weg, Speltbloem 100 % erbij), dan
    houdt het recept zijn batch, zoals op main. Het oude meel gaat eerst naar 0 % (G4: de batch
    blijft) en weegt dan niets meer als het weggaat (G3). Anders volgt het weghalen de regeltabel
    (G3: de rest houdt zijn gewicht), zoals een wissel in grammen of een gedeeltelijke wijziging.
    """
    if not weg_meel or vorm.rekenwijze != Rekenwijze.PCT or vorm.basisdeeg is not None:
        return vorm
    oud = frozenset(w.sleutel for w in weg_meel)
    nieuw = _meelbasis(vorm, zonder=oud)
    if nieuw <= 0 or nieuw != _meelbasis(start):
        return vorm
    for sleutel in oud:
        uitkomst = pas_toe(vorm, ZetRegel(sleutel, "pct", som.NUL))
        if isinstance(uitkomst, Geweigerd):
            return vorm
        vorm = uitkomst
    return vorm


def _stuk_of_batch(vorm: Vorm, wijziging: Wijziging) -> Vorm | Geweigerd:
    if isinstance(wijziging, ZetBasisdeeg):
        return Geweigerd("V-variant-basisdeeg", variant.GEEN_VARIANT)
    if vorm.per_batch and isinstance(wijziging, ZetAantal):
        return batch.zet_aantal(vorm, wijziging)
    if isinstance(wijziging, ZetPerBatch):
        return batch.zet_per_batch(vorm, wijziging)
    if vorm.per_batch and isinstance(wijziging, ZetStandaardbatch):
        return Geweigerd("V-batch", "Per batch volgt het stuksgewicht uit de batch.")
    if isinstance(wijziging, ZetRegel):
        return stuk.zet_regel(vorm, wijziging)
    if isinstance(wijziging, NieuweRegel):
        return stuk.nieuwe_regel(vorm, wijziging, nieuwe_sleutel(vorm))
    if isinstance(wijziging, VerwijderRegel):
        return stuk.verwijder_regel(vorm, wijziging)
    if isinstance(wijziging, ZetBatch):
        return stuk.zet_batch(vorm, wijziging)
    if isinstance(wijziging, ZetVerlies):
        return stuk.zet_verlies(vorm, wijziging)
    if isinstance(wijziging, ZetAantal):
        return stuk.zet_aantal(vorm, wijziging)
    if isinstance(wijziging, ZetStandaardbatch):
        return stuk.zet_standaardbatch(vorm, wijziging)
    raise NotImplementedError(f"{type(wijziging).__name__}: geen tak")

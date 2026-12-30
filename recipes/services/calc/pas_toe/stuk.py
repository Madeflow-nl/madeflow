"""Takken voor een deeg zonder basisdeeg of subrecept: met meel (``pct``) en zonder meel (``gram``).

Zuivere functies op de vorm (geen database). Procentdeeg: ``meel = batch / (som % / 100)`` en een
regel weegt ``% x meel / 100`` (zoals ``engine._calc_pct``). Gramdeeg: elke regel een gewicht, de
batch is de som. Afronding: percentage 4 decimalen, gram en batch 0,01 g.

Stuk volgt: het stuksgewicht is geen invoer (R16e, geen ``ZetStuk`` meer). Verandert een tak de
batch of het verlies, dan wordt een gevuld stuk ``batch / aantal / verliesfactor``
(``batch_yield.stuksgewicht_uit``, de enige formule); een tak die de batch niet raakt (G4, G8)
laat het stuk staan. De bakker typt de batch (``ZetBatch``, G5: alles naar rato) of het
productgewicht (productscherm).
"""

from __future__ import annotations

from dataclasses import replace
from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import ValidationError

from recipes.constants import Rekenwijze
from recipes.services.batch_yield import stuksgewicht_uit
from recipes.services.calc.pas_toe import som
from recipes.services.calc.pas_toe.vorm import (
    MEEL_NODIG,
    Geweigerd,
    NieuweRegel,
    RegelVorm,
    Sleutel,
    VerwijderRegel,
    Vorm,
    ZetAantal,
    ZetBatch,
    ZetRegel,
    ZetStandaardbatch,
    ZetVerlies,
)

Q4 = Decimal("0.0001")
Q2 = Decimal("0.01")
MAX_PCT = Decimal("99999.9999")
MAX_GRAM = Decimal("99999999.99")
HONDERD = Decimal(100)


def _pct(waarde: Decimal) -> Decimal:
    return waarde.quantize(Q4, rounding=ROUND_HALF_UP)


def _gram(waarde: Decimal) -> Decimal:
    return waarde.quantize(Q2, rounding=ROUND_HALF_UP)


def ongeldig(waarde: Decimal, grens: Decimal = MAX_GRAM) -> Geweigerd | None:
    """V-rest0 en de buitendeur: negatief, niet eindig of groter dan de kolom."""
    if not waarde.is_finite() or waarde < 0 or waarde > grens:
        return Geweigerd("V-rest0", "Vul een getal van 0 of meer in.")
    return None


def stuk_volgt(vorm: Vorm) -> Vorm:
    """Per batch altijd, per stuk alleen een gevuld stuk: batch / aantal / verliesfactor."""
    if vorm.batch_g is None or vorm.batch_g <= 0 or (vorm.stuk is None and not vorm.per_batch):
        return vorm
    try:
        return replace(vorm, stuk=stuksgewicht_uit(vorm.batch_g, vorm.verliesfactor(), vorm.aantal))
    except ValidationError:
        return vorm


def meel(vorm: Vorm) -> Decimal:
    """Het meel van een procentdeeg op de batch (0 zonder batch of percentages); de procenten
    van de koppels tellen mee (``som.noemer``)."""
    return som.noemer(vorm)


def grammen(vorm: Vorm) -> dict[Sleutel, Decimal]:
    """Per regel het gewicht op de batch (onafgerond)."""
    if not som.is_procent(vorm):
        return {r.sleutel: r.getal or Decimal(0) for r in vorm.regels}
    m = meel(vorm)
    return {
        r.sleutel: (r.getal or Decimal(0)) if r.vast else (r.getal or Decimal(0)) * m / HONDERD
        for r in vorm.regels
    }


def _met_grammen(
    vorm: Vorm,
    nieuw: dict[Sleutel, Decimal],
    regels: tuple[RegelVorm, ...],
    getypt: ZetRegel | None = None,
) -> Vorm | Geweigerd:
    """Zet elke regel op het gegeven gewicht. Procentdeeg: meel = som van de meelregels, alle %
    opnieuw (V-meelregel); gramdeeg: de grammen zelf (de getypte regel op zijn afronding,
    ``som.gram_getypt``; de andere zoals ze bewaard waren). De koppels houden hun gewicht. De
    batch is de som."""
    koppels = som.koppel_grammen(vorm)
    batch = sum(nieuw.values(), Decimal(0)) + sum(koppels.values(), Decimal(0))
    if batch <= 0:
        return Geweigerd("V-rest0", "Een recept zonder gewicht kan niet.")
    if vorm.rekenwijze == Rekenwijze.GRAM:
        uit = tuple(replace(r, getal=_bewaard(r.sleutel, nieuw, getypt)) for r in regels)
        totaal = sum((r.getal or Decimal(0) for r in uit), Decimal(0))
        na = replace(vorm, regels=uit)
        fijn = getypt is not None and getypt.fijn
        return stuk_volgt(
            replace(na, batch_g=som.batch(totaal + sum(koppels.values(), Decimal(0)), na, fijn))
        )
    m = sum((nieuw[r.sleutel] for r in regels if r.is_flour), Decimal(0))
    if m <= 0:
        return Geweigerd("V-meelregel", MEEL_NODIG)
    fijn = getypt is not None and getypt.fijn
    uit = tuple(
        replace(r, getal=som.pct_getypt(nieuw[r.sleutel] / m * HONDERD, fijn), vast=False)
        for r in regels
    )
    # Een voordeeg in procenten is een deel van het meel (besluit productowner procentdeeg): het houdt
    # zijn % en schuift mee als het meel in gram verandert (bakkersproef 10 dec 2026, 2: desem
    # 12 % werd 9,6 %). Een koppel in gram houdt zijn gewicht, zoals voorheen.
    meegeschoven = {
        k.sleutel: (k.getal or Decimal(0)) * m / HONDERD
        for k in vorm.koppels
        if k.rekenwijze == Rekenwijze.PCT and not som.is_rest(k)
    }
    batch += sum(meegeschoven.values(), Decimal(0)) - sum(
        (koppels[s] for s in meegeschoven), Decimal(0)
    )
    kop = tuple(
        (
            k
            if som.is_rest(k) or k.sleutel in meegeschoven
            else replace(
                k,
                rekenwijze=Rekenwijze.PCT,
                getal=som.pct_getypt(koppels[k.sleutel] / m * HONDERD, fijn),
            )
        )
        for k in vorm.koppels
    )
    na = replace(vorm, regels=uit, koppels=kop)
    return stuk_volgt(replace(na, batch_g=som.batch(batch, na, fijn)))


def _bewaard(sleutel: Sleutel, nieuw: dict[Sleutel, Decimal], getypt: ZetRegel | None) -> Decimal:
    if getypt is not None and getypt.sleutel == sleutel:
        return som.gram_getypt(nieuw[sleutel], getypt.fijn)
    return som.bewaar(nieuw[sleutel])


def zet_regel(vorm: Vorm, w: ZetRegel) -> Vorm | Geweigerd:
    """G1, G3, G4, G8, V-gram, V-meelregel, V-rest0, Tolerantie.

    Gram in een procentdeeg (G1, G3): het meel blijft, het percentage wordt ``gram / meel x 100``
    en de batch groeit met het verschil. Gram op een meelregel (V-meelregel): de andere regels
    blijven op gram, alle percentages opnieuw; een voordeeg in procenten houdt zijn % van het meel
    en schuift mee (bakkersproef 10 dec 2026). % typen (G4): de batch blijft. Gramdeeg (V-gram):
    het gewicht zelf, de batch is de som. Dezelfde waarde (G8): de vorm blijft gelijk.
    """
    regel = next((r for r in vorm.regels if r.sleutel == w.sleutel), None)
    if regel is None:
        return Geweigerd("V-rest0", "Deze regel staat niet in het recept.")
    fout = ongeldig(w.waarde, MAX_PCT if w.eenheid == "pct" else MAX_GRAM)
    if fout is not None:
        return fout
    if w.eenheid == "pct":
        if vorm.rekenwijze == Rekenwijze.GRAM:
            return Geweigerd("V-gram", "Een deeg zonder meel kent geen percentages.")
        nieuw_pct = _pct(w.waarde)
        if nieuw_pct == regel.getal:
            return vorm
        regels = tuple(replace(r, getal=nieuw_pct) if r is regel else r for r in vorm.regels)
        return replace(vorm, regels=regels)
    huidig = grammen(vorm)
    if som.zelfde_gram(huidig[regel.sleutel], w.waarde, w.fijn):
        return vorm
    if vorm.rekenwijze == Rekenwijze.PCT and not regel.is_flour:
        m = meel(vorm)
        if m <= 0:
            return Geweigerd("G1", MEEL_NODIG)
        nieuw_pct = som.pct_getypt(w.waarde / m * HONDERD, w.fijn)
        regels = tuple(replace(r, getal=nieuw_pct) if r is regel else r for r in vorm.regels)
        nieuw = replace(vorm, regels=regels)
        return stuk_volgt(replace(nieuw, batch_g=som.batch_uit(nieuw, m, w.fijn)))
    return _met_grammen(vorm, {**huidig, regel.sleutel: w.waarde}, vorm.regels, w)


def nieuwe_regel(vorm: Vorm, w: NieuweRegel, sleutel: Sleutel) -> Vorm | Geweigerd:
    """Een regel erbij: als een regel van 0 die daarna getypt wordt (G3 of G4)."""
    nul = RegelVorm(
        sleutel=sleutel,
        ingredient_id=w.ingredient_id,
        getal=Decimal(0),
        is_flour=w.is_flour,
        is_weekwater=w.is_weekwater,
        volgorde=max((r.volgorde for r in vorm.regels), default=-1) + 1,
    )
    if w.is_flour and vorm.rekenwijze == Rekenwijze.PCT and w.eenheid == "gram":
        nieuw = {**grammen(vorm), sleutel: w.waarde}
        fout = ongeldig(w.waarde)
        getypt = ZetRegel(sleutel, "gram", w.waarde, fijn=w.fijn)
        return fout or _met_grammen(vorm, nieuw, (*vorm.regels, nul), getypt)
    return zet_regel(
        replace(vorm, regels=(*vorm.regels, nul)),
        ZetRegel(sleutel, w.eenheid, w.waarde, fijn=w.fijn),
    )


def naar_procent(vorm: Vorm) -> Vorm:
    """LV (regel "leeg vel", besluit productowner 10 dec 2026 "1a"): een leeg recept dat bij de eerste
    opslag meel krijgt, wordt een procentdeeg, zoals aanmaken het altijd deed. Het meel is de
    noemer; de grammen en de batch blijven, ook een koppel wordt een percentage van het meel.
    Zonder meel, of al in procenten: dezelfde vorm."""
    meel_g = sum((r.getal or Decimal(0) for r in vorm.regels if r.is_flour), Decimal(0))
    if som.is_procent(vorm) or meel_g <= 0:
        return vorm
    regels = tuple(
        replace(r, getal=_pct((r.getal or Decimal(0)) * HONDERD / meel_g), vast=False)
        for r in vorm.regels
    )
    koppels = tuple(
        (
            k
            if som.is_rest(k)
            else replace(
                k,
                rekenwijze=Rekenwijze.PCT,
                getal=_pct((k.getal or Decimal(0)) * HONDERD / meel_g),
            )
        )
        for k in vorm.koppels
    )
    return replace(vorm, rekenwijze=Rekenwijze.PCT, regels=regels, koppels=koppels)


def verwijder_regel(vorm: Vorm, w: VerwijderRegel) -> Vorm | Geweigerd:
    """Weg is gewicht 0 (G3): de andere regels houden hun gewicht, de batch krimpt."""
    huidig = grammen(vorm)
    if w.sleutel not in huidig:
        return Geweigerd("V-rest0", "Deze regel staat niet in het recept.")
    over = tuple(r for r in vorm.regels if r.sleutel != w.sleutel)
    return _met_grammen(vorm, {k: v for k, v in huidig.items() if k != w.sleutel}, over)


def zet_batch(vorm: Vorm, w: ZetBatch) -> Vorm | Geweigerd:
    """G5: alles naar rato, de verhouding blijft."""
    fout = ongeldig(w.gram)
    if fout is not None or w.gram <= 0:
        return fout or Geweigerd("V-rest0", "Een batch weegt meer dan 0 gram.")
    if not som.is_procent(vorm):
        oud = sum((r.getal or Decimal(0) for r in vorm.regels), Decimal(0))
        oud += sum((k.getal or Decimal(0) for k in vorm.koppels), Decimal(0))
        if oud <= 0:
            return Geweigerd("V-gram", "Dit recept heeft nog geen gewichten.")
        if som.zelfde_batch(oud, w.gram):
            return vorm
        regels = tuple(
            replace(r, getal=_gram((r.getal or Decimal(0)) * w.gram / oud)) for r in vorm.regels
        )
        koppels = tuple(
            replace(k, getal=_gram((k.getal or Decimal(0)) * w.gram / oud)) for k in vorm.koppels
        )
        totaal = sum((r.getal or Decimal(0) for r in regels), Decimal(0))
        totaal += sum((k.getal or Decimal(0) for k in koppels), Decimal(0))
        nieuw = replace(vorm, regels=regels, koppels=koppels)
        return stuk_volgt(replace(nieuw, batch_g=som.batch(totaal, nieuw)))
    if som.zelfde_batch(vorm.batch_g, w.gram):
        return vorm
    return stuk_volgt(replace(vorm, batch_g=som.batch(w.gram, vorm)))


def zet_verlies(vorm: Vorm, w: ZetVerlies) -> Vorm | Geweigerd:
    """G6: de batch blijft; het stuk volgt."""
    for waarde in (w.productie, w.bak):
        # Onder 100: verlies is een percentage van het deeg; bij 100 % blijft er niets over.
        if waarde is not None and (ongeldig(waarde, HONDERD) is not None or waarde >= HONDERD):
            return Geweigerd("G6", "Verlies is een percentage van 0 tot 100.")
    if (w.productie, w.bak) == (vorm.productieverlies, vorm.bakverlies):
        return vorm
    nieuw = replace(vorm, productieverlies=w.productie, bakverlies=w.bak)
    if vorm.per_batch or vorm.stuk is None or vorm.stuk <= 0:
        return stuk_volgt(nieuw)
    # Per stuk naar rato van de verliesfactor (R6f): bij een kloppend recept hetzelfde stuk als
    # batch / aantal / verlies; bij oude grammen voor een andere batch springt het stuk niet.
    return replace(nieuw, stuk=_gram(vorm.stuk * vorm.verliesfactor() / nieuw.verliesfactor()))


def _batch_uit_stuk(vorm: Vorm) -> Vorm | Geweigerd:
    if vorm.stuk is None or vorm.stuk <= 0:
        return Geweigerd("G5", "Vul eerst een gewicht per stuk in.")
    doel = vorm.aantal * vorm.stuk * vorm.verliesfactor()
    uit = zet_batch(vorm, ZetBatch(som.batch(doel, vorm)))
    return uit if isinstance(uit, Geweigerd) else replace(uit, stuk=vorm.stuk)


def zet_aantal(vorm: Vorm, w: ZetAantal) -> Vorm | Geweigerd:
    """Per stuk (productowner 8 dec "alles schaalt mee"): het stuk blijft en de batch schaalt mee met
    het aantal (naar rato, G5); zonder batch aantal x stuk x verlies, zonder stuk
    alleen het aantal."""
    if w.aantal < 1:
        return Geweigerd("V-rest0", "Het aantal is minimaal 1.")
    if w.aantal == vorm.aantal:
        return vorm
    nieuw = replace(vorm, aantal=w.aantal)
    if vorm.stuk is None:
        return nieuw
    if not vorm.batch_g or vorm.batch_g <= 0:
        return _batch_uit_stuk(nieuw)
    uit = zet_batch(nieuw, ZetBatch(som.batch(vorm.batch_g * w.aantal / vorm.aantal, vorm)))
    return uit if isinstance(uit, Geweigerd) else replace(uit, stuk=vorm.stuk)


def zet_standaardbatch(vorm: Vorm, w: ZetStandaardbatch) -> Vorm | Geweigerd:
    """Terug naar aantal x stuk x verlies."""
    return _batch_uit_stuk(vorm)

"""Takken voor een variant op een basisdeeg (V-variant, V-variant-zm, V-variant-batch,
V-variant-op-variant). Zuivere functies op de vorm.

Een variant bewaart per eigen regel en per koppel een percentage van het meel van het basisdeeg
(``som.noemer``); het basisdeeg is de rest. Een extra typen, in gram of in %, laat het basisdeeg
staan en laat de batch groeien met het verschil, zoals ``variantgewicht.leg_variantgewicht_vast``
en ``vaste_gewichten._variantstand`` nu bij opslaan doen. Heeft het basisdeeg geen meel
(V-variant-zm), dan geldt het percentage tegen het hele basisdeeg (de motor rekent dat sinds
R7a).
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

from recipes.constants import ComponentRole, Rekenwijze
from recipes.services.calc.pas_toe import som
from recipes.services.calc.pas_toe.stuk import MAX_GRAM, MAX_PCT, ongeldig, stuk_volgt, zet_batch
from recipes.services.calc.pas_toe.vorm import (
    BasisdeegInfo,
    Eenheid,
    Geweigerd,
    KindInfo,
    KoppelVorm,
    NieuwKoppel,
    RegelVorm,
    Sleutel,
    Vorm,
    ZetBasisdeeg,
    ZetBatch,
    ZetPerBatch,
)

GEEN_BASIS = "Het basisdeeg van deze variant heeft geen gewicht; vul eerst een batch in."
PER_BATCH = "Een variant op een basisdeeg kan niet per batch."
GEEN_VARIANT = "Dit recept heeft geen basisdeeg."


def weiger_per_batch(vorm: Vorm, w: ZetPerBatch) -> Vorm | Geweigerd:
    """V-variant-batch: per batch aan kan niet (de melding van ``variantslot.weigerPerBatch``)."""
    if w.aan:
        return Geweigerd("V-variant-batch", PER_BATCH)
    return vorm if not vorm.per_batch else replace(vorm, per_batch=False)


def weiger_variant_op_variant(kind: KindInfo) -> Geweigerd | None:
    """V-variant-op-variant: een basisdeeg dat zelf een variant is, kan niet."""
    if kind.variant_van is None:
        return None
    return Geweigerd(
        "V-variant-op-variant",
        f"**{kind.naam}** is zelf een variant van **{kind.variant_van}**. "
        f"Kies **{kind.variant_van}** als basisdeeg.",
    )


def _getal(n: Decimal, eenheid: Eenheid, waarde: Decimal, fijn: bool) -> Decimal | Geweigerd:
    fout = ongeldig(waarde, MAX_PCT if eenheid == "pct" else MAX_GRAM)
    if fout is not None:
        return fout
    if eenheid == "pct":
        return som.pct(waarde)
    if n <= 0:
        return Geweigerd("V-variant", GEEN_BASIS)
    return som.pct_getypt(waarde / n * som.HONDERD, fijn)


def _met(vorm: Vorm, n: Decimal, fijn: bool = False, **velden: object) -> Vorm:
    """De nieuwe vorm met dezelfde noemer: het basisdeeg blijft, de batch volgt.

    *fijn* (getypt bij N keer het recept): de batch op 0,0001 g, zodat de noemer gelijk blijft en
    N keer weer precies het getypte getal is. Op 0,01 g schoof getypt 463.165 g op 50x naar
    463.166 (VOOR_PO 15; zichtbaar sinds verlies een percentage van het deeg is, 10 dec 2026).
    """
    nieuw = replace(vorm, rekenwijze=Rekenwijze.PCT, **velden)  # type: ignore[arg-type]
    return stuk_volgt(replace(nieuw, batch_g=som.batch_uit(nieuw, n, fijn)))


def zet_basisdeeg(vorm: Vorm, w: ZetBasisdeeg) -> Vorm | Geweigerd:
    """V-variant-basisdeeg (besluit productowner 10 dec 2026, "2a": "Het basisdeeg wordt wat je typt, de
    rozijnen blijven staan"). Het basisdeegveld toont het basisdeeg zelf: de eigen losse regels
    staan sinds 11 dec 2026 in het blok "Extra voor dit brood" en de eigen subrecepten in hun eigen
    blok (``gewichtveld.js``, ``blokTotaalGram``). Het basisdeeg wordt *w.gram*; elke eigen regel
    en elk eigen subrecept houdt zijn gewicht (een nieuw percentage van het nieuwe meel), de batch
    volgt (``_met``).

    Tot 11 dec telden de eigen regels mee in het getypte blok: met Rozijnen 250 g werd 2000 g dan
    basisdeeg ca. 1740 g en rozijnen ca. 260 g (koude blik recepten 11 dec 2026, H1).

    Zonder eigen regel of subrecept is het basisdeeg de batch: dan precies ``stuk.zet_batch`` (G5),
    zoals het basisdeegveld daar altijd werkte. De vorm is al genormaliseerd (``pas_toe``, K1): geen
    vaste gewichten meer.
    """
    eigen = [k for k in vorm.koppels if not som.is_rest(k)]
    if not eigen and not vorm.regels:
        return zet_batch(vorm, ZetBatch(w.gram))
    fout = ongeldig(w.gram)
    if fout is not None or w.gram <= 0:
        return fout or Geweigerd("V-rest0", "Het basisdeeg weegt meer dan 0 gram.")
    n = som.noemer(vorm)
    rest = som.rest_pct(vorm)
    if n <= 0 and not eigen and rest > 0:
        # Nog geen batch en alleen losse regels: hun gewicht is 0, er valt niets te houden. Het
        # basisdeeg wordt wat je typt en de regels houden hun percentage van het nieuwe meel, de
        # batch volgt. Tot de klikproef recepten 2 (11 dec 2026, oranje 8) werd het getypte getal
        # de batch: 2000 typen gaf basisdeeg 1910 en rozijnen 90.
        return _met(vorm, w.gram * som.HONDERD / rest)
    if n <= 0 or rest <= 0:
        return Geweigerd("V-variant", GEEN_BASIS)
    nieuw_n = w.gram * som.HONDERD / rest
    grammen = som.koppel_grammen(vorm)
    koppels = tuple(
        (
            k
            if som.is_rest(k)
            else replace(k, getal=som.pct(grammen[k.sleutel] / nieuw_n * som.HONDERD))
        )
        for k in vorm.koppels
    )
    # Een eigen regel is een percentage van het meel: zelfde gram = getal x oud meel / nieuw meel.
    regels = tuple(
        replace(r, getal=som.pct((r.getal or som.NUL) * n / nieuw_n)) for r in vorm.regels
    )
    return _met(vorm, nieuw_n, koppels=koppels, regels=regels)


def zet_regel(
    vorm: Vorm, sleutel: Sleutel, eenheid: Eenheid, waarde: Decimal, fijn: bool = False
) -> Vorm | Geweigerd:
    """V-variant en V-variant-zm voor een eigen regel (ook een meelregel, K6): het basisdeeg
    blijft, de regel wordt een percentage van zijn meel, de batch groeit met het verschil."""
    regel = next((r for r in vorm.regels if r.sleutel == sleutel), None)
    if regel is None:
        return Geweigerd("V-rest0", "Deze regel staat niet in het recept.")
    n = som.noemer(vorm)
    getal = _getal(n, eenheid, waarde, fijn)
    if isinstance(getal, Geweigerd):
        return getal
    if getal == regel.getal:
        return vorm
    regels = tuple(replace(r, getal=getal) if r is regel else r for r in vorm.regels)
    return _met(vorm, n, fijn, regels=regels)


def zet_koppel(
    vorm: Vorm, sleutel: Sleutel, eenheid: Eenheid, waarde: Decimal, fijn: bool = False
) -> Vorm | Geweigerd:
    """V-variant voor een koppel (K4 vulling, K5 glazuur): een percentage van het basisdeegmeel;
    een ander getal elders laat dit gewicht staan, want het basisdeeg blijft."""
    koppel = next((k for k in vorm.koppels if k.sleutel == sleutel), None)
    if koppel is None:
        return Geweigerd("V-sub", "Dit subrecept staat niet in het recept.")
    if som.is_rest(koppel):
        return Geweigerd("V-variant", "Het basisdeeg is de rest; zijn gewicht volgt vanzelf.")
    n = som.noemer(vorm)
    getal = _getal(n, eenheid, waarde, fijn)
    if isinstance(getal, Geweigerd):
        return getal
    if getal == koppel.getal:
        return vorm
    koppels = tuple(
        replace(k, getal=getal, rekenwijze=Rekenwijze.PCT) if k is koppel else k
        for k in vorm.koppels
    )
    return _met(vorm, n, fijn, koppels=koppels)


def nieuwe_regel(
    vorm: Vorm, regel: RegelVorm, eenheid: Eenheid, waarde: Decimal, fijn: bool = False
) -> Vorm | Geweigerd:
    """Een eigen regel erbij: een regel van 0 die daarna getypt wordt."""
    return zet_regel(
        replace(vorm, regels=(*vorm.regels, regel)), regel.sleutel, eenheid, waarde, fijn
    )


def nieuw_koppel(
    vorm: Vorm, koppel: KoppelVorm, eenheid: Eenheid, waarde: Decimal, fijn: bool = False
) -> Vorm | Geweigerd:
    if koppel.rol == ComponentRole.BASISDEEG:
        return Geweigerd("V-variant", "Een variant heeft al een basisdeeg.")
    return zet_koppel(
        replace(vorm, koppels=(*vorm.koppels, koppel)), koppel.sleutel, eenheid, waarde, fijn
    )


def verwijder(vorm: Vorm, sleutel: Sleutel) -> Vorm | Geweigerd:
    """Een eigen regel of koppel weg: het basisdeeg blijft, de batch krimpt."""
    koppel = next((k for k in vorm.koppels if k.sleutel == sleutel), None)
    if koppel is not None and som.is_rest(koppel):
        return Geweigerd("V-variant", "Het basisdeeg haal je weg met Ontkoppelen.")
    regels = tuple(r for r in vorm.regels if r.sleutel != sleutel)
    koppels = tuple(k for k in vorm.koppels if k.sleutel != sleutel)
    if len(regels) + len(koppels) == len(vorm.regels) + len(vorm.koppels):
        return Geweigerd("V-rest0", "Deze regel staat niet in het recept.")
    return _met(vorm, som.noemer(vorm), regels=regels, koppels=koppels)


def koppel_aan(vorm: Vorm, w: NieuwKoppel, sleutel: Sleutel) -> Vorm | Geweigerd:
    """Koppel aan bestaand deeg (regeltabel-aanvulling, R13a): het gewone deeg wordt een variant.

    Wat ``plan_koppelen`` wegzet (*w.weg*: eigen meel, wat het basisdeeg al levert, regels zonder
    percentage en subrecepten met meel) gaat weg; de extra's houden hun percentage, nu van het
    meel van het basisdeeg. Het basisdeeg wordt de rest. De batch blijft (het recept houdt zijn
    batch), dus stuk en aantal ook.
    """
    kind = w.kind
    assert kind is not None  # nieuw_koppel weigert zonder kind
    regels = tuple(r for r in vorm.regels if r.sleutel not in w.weg)
    koppels = tuple(k for k in vorm.koppels if k.sleutel not in w.weg)
    if any(r.is_flour or r.getal is None for r in regels):
        return Geweigerd(
            "V-koppel", "Eigen meel en regels zonder percentage gaan weg bij koppelen."
        )
    rest = KoppelVorm(
        sleutel=sleutel,
        kind_id=w.kind_id,
        rol=ComponentRole.BASISDEEG,
        rekenwijze=Rekenwijze.REST,
        getal=None,
        volgorde=0,
    )
    return replace(
        vorm,
        rekenwijze=Rekenwijze.PCT,
        regels=regels,
        koppels=(rest, *koppels),
        basisdeeg=BasisdeegInfo(kind_id=w.kind_id, meel_per_gram=kind.meel_per_gram),
    )

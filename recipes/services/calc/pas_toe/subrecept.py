"""Takken voor subrecepten (V-sub) en voor een regel van een subrecept in zijn ouder
(V-kindregel). Zuivere functies op de vorm.

V-sub: in een procentdeeg is een koppel een percentage van het meel erboven, in een gramdeeg een
gewicht. Een gewicht typen werkt zoals G3 op koppelniveau: dat gewicht en de rest blijven, de
batch groeit; een % typen zoals G4. Een gedeeld subrecept wordt nooit vanuit de ouder gewijzigd.
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

from recipes.constants import ComponentRole, Rekenwijze
from recipes.services.calc.pas_toe import som, variant
from recipes.services.calc.pas_toe.stuk import MAX_GRAM, MAX_PCT, ongeldig, stuk_volgt
from recipes.services.calc.pas_toe.vorm import (
    MEEL_NODIG,
    Geweigerd,
    KoppelVorm,
    NieuweKindregel,
    NieuweRegel,
    NieuwKoppel,
    Sleutel,
    VerwijderKindregel,
    VerwijderKoppel,
    VerwijderRegel,
    Vorm,
    Wijziging,
    ZetKindregel,
    ZetKoppel,
    ZetRegel,
)

GEDEELD = (
    "Dit subrecept wordt ook in een ander recept gebruikt. Wijzig het in het subrecept zelf, "
    "of maak er een proef van."
)


def zet_koppel(vorm: Vorm, w: ZetKoppel) -> Vorm | Geweigerd:
    """V-sub: een koppelgewicht of -percentage typen."""
    if vorm.basisdeeg is not None:
        return variant.zet_koppel(vorm, w.sleutel, w.eenheid, w.waarde, w.fijn)
    koppel = next((k for k in vorm.koppels if k.sleutel == w.sleutel), None)
    if koppel is None:
        return Geweigerd("V-sub", "Dit subrecept staat niet in het recept.")
    fout = ongeldig(w.waarde, MAX_PCT if w.eenheid == "pct" else MAX_GRAM)
    if fout is not None:
        return fout
    if not som.is_procent(vorm):
        if w.eenheid == "pct":
            return Geweigerd("V-gram", "Een deeg zonder meel kent geen percentages.")
        return _vervang(vorm, koppel, som.gram_getypt(w.waarde, w.fijn), Rekenwijze.GRAM, None)
    m = som.noemer(vorm)
    if w.eenheid == "pct":
        if som.pct(w.waarde) == koppel.getal:
            return vorm
        return _koppels(vorm, koppel, som.pct(w.waarde), Rekenwijze.PCT)
    if m <= 0:
        return Geweigerd("V-sub", MEEL_NODIG)
    getal = som.pct_getypt(w.waarde / m * som.HONDERD, w.fijn)
    return _vervang(vorm, koppel, getal, Rekenwijze.PCT, m)


def _koppels(vorm: Vorm, koppel: KoppelVorm, getal: Decimal, rekenwijze: str = "") -> Vorm:
    return replace(
        vorm,
        koppels=tuple(
            replace(k, getal=getal, rekenwijze=rekenwijze or k.rekenwijze) if k is koppel else k
            for k in vorm.koppels
        ),
    )


def _vervang(
    vorm: Vorm, koppel: KoppelVorm, getal: Decimal, rekenwijze: str, m: Decimal | None
) -> Vorm:
    """Het koppel krijgt *getal*; procentdeeg: het meel blijft (G3), gramdeeg: de som."""
    if getal == koppel.getal and rekenwijze == koppel.rekenwijze:
        return vorm
    nieuw = _koppels(vorm, koppel, getal, rekenwijze)
    if m is not None:
        return stuk_volgt(replace(nieuw, batch_g=som.batch_uit(nieuw, m)))
    totaal = sum((r.getal or som.NUL for r in nieuw.regels), som.NUL)
    totaal += sum((k.getal or som.NUL for k in nieuw.koppels), som.NUL)
    return stuk_volgt(replace(nieuw, batch_g=som.batch(totaal, nieuw)))


def nieuw_koppel(vorm: Vorm, w: NieuwKoppel, sleutel: Sleutel) -> Vorm | Geweigerd:
    """V-sub: een subrecept erbij (een koppel van 0 dat daarna getypt wordt). Weigert een kind
    van een andere bakkerij, een kring (``validate_no_circular_ref``) en een variant als
    basisdeeg (V-variant-op-variant)."""
    kind = w.kind
    if kind is None or kind.recept_id != w.kind_id or kind.tenant_id != vorm.tenant_id:
        return Geweigerd("V-sub", "Dit subrecept hoort niet bij deze bakkerij.")
    if vorm.recept_id in kind.nakomelingen or kind.recept_id == vorm.recept_id:
        return Geweigerd("V-sub", "Dit subrecept gebruikt dit recept zelf; dat geeft een kring.")
    if w.rol == ComponentRole.BASISDEEG:
        fout = variant.weiger_variant_op_variant(kind)
        if fout is not None or vorm.basisdeeg is not None:
            return fout or Geweigerd("V-variant", "Een variant heeft al een basisdeeg.")
        return variant.koppel_aan(vorm, w, sleutel)
    rekenwijze = Rekenwijze.PCT if som.is_procent(vorm) else Rekenwijze.GRAM
    nul = KoppelVorm(
        sleutel=sleutel,
        kind_id=w.kind_id,
        rol=w.rol,
        rekenwijze=rekenwijze,
        getal=som.NUL,
        volgorde=max((k.volgorde for k in vorm.koppels), default=-1) + 1,
        # Zit het al in een ander recept, dan is het gedeeld: een regel erin weigert hier zoals
        # bij een bestaand gedeeld koppel (koude blik f87a5ff34, L1).
        ouders=kind.ouders + 1,
    )
    if vorm.basisdeeg is not None:
        return variant.nieuw_koppel(vorm, nul, w.eenheid, w.waarde, w.fijn)
    return zet_koppel(
        replace(vorm, koppels=(*vorm.koppels, nul)),
        ZetKoppel(sleutel, w.eenheid, w.waarde, fijn=w.fijn),
    )


def verwijder_koppel(vorm: Vorm, w: VerwijderKoppel) -> Vorm | Geweigerd:
    """V-sub: een subrecept weg is gewicht 0 (G3): de rest houdt zijn gewicht."""
    if vorm.basisdeeg is not None:
        return variant.verwijder(vorm, w.sleutel)
    koppel = next((k for k in vorm.koppels if k.sleutel == w.sleutel), None)
    if koppel is None:
        return Geweigerd("V-sub", "Dit subrecept staat niet in het recept.")
    m = som.noemer(vorm) if som.is_procent(vorm) else None
    # Ook een eerder in deze lijst gewijzigd subrecept gaat eruit: los is het niet meer van dit
    # recept, en schrijven zou het voor andere recepten wijzigen (koude blik 7f7b4953d, M6).
    nieuw = replace(
        vorm,
        koppels=tuple(k for k in vorm.koppels if k is not koppel),
        kinderen=tuple(v for v in vorm.kinderen if v.recept_id != koppel.kind_id),
    )
    if m is not None:
        return stuk_volgt(replace(nieuw, batch_g=som.batch_uit(nieuw, m)))
    totaal = sum((r.getal or som.NUL for r in nieuw.regels), som.NUL)
    totaal += sum((k.getal or som.NUL for k in nieuw.koppels), som.NUL)
    return stuk_volgt(replace(nieuw, batch_g=som.batch(totaal, nieuw)))


def _kind_en_schaal(vorm: Vorm, kind_id: int) -> tuple[KoppelVorm, Vorm, Decimal] | Geweigerd:
    """Het koppel en de vorm van subrecept *kind_id* met zijn schaal in deze ouder
    (``koppelgewicht / batch van het kind``), of de weigering van V-kindregel."""
    koppel = next((k for k in vorm.koppels if k.kind_id == kind_id), None)
    kind = next((v for v in vorm.kinderen if v.recept_id == kind_id), None)
    if koppel is None or som.is_rest(koppel):
        return Geweigerd("V-kindregel", "Dit subrecept staat niet in het recept.")
    if koppel.ouders > 1:
        return Geweigerd("V-kindregel", GEDEELD)
    if kind is None or kind.tenant_id != vorm.tenant_id:
        return Geweigerd("V-kindregel", "Dit subrecept hoort niet bij deze bakkerij.")
    if not kind.regels and not kind.koppels and not kind.batch_g:
        # Een leeg subrecept (net aangemaakt): zijn eerste regels zijn zijn eigen grammen en het
        # koppel volgt wat het weegt (bakkersproef 10 dec 2026, 3; leeg vel).
        return koppel, kind, som.EEN
    koppelgewicht = som.koppel_grammen(vorm)[koppel.sleutel]
    if not kind.batch_g or kind.batch_g <= 0 or koppelgewicht <= 0:
        return Geweigerd("V-kindregel", "Dit subrecept heeft nog geen gewicht in dit recept.")
    return koppel, kind, koppelgewicht / kind.batch_g


def _op_kind(w: ZetKindregel | NieuweKindregel | VerwijderKindregel, schaal: Decimal) -> Wijziging:
    """De wijziging op het kind zelf, op zijn eigen schaal (in gram: ``waarde / s``)."""
    if isinstance(w, VerwijderKindregel):
        return VerwijderRegel(w.sleutel)
    waarde = w.waarde if w.eenheid == "pct" else w.waarde / schaal
    if isinstance(w, ZetKindregel):
        return ZetRegel(w.sleutel, w.eenheid, waarde, fijn=w.fijn)
    return NieuweRegel(w.ingredient_id, w.eenheid, waarde, is_flour=w.is_flour, fijn=w.fijn)


def zet_kindregel(
    vorm: Vorm, w: ZetKindregel | NieuweKindregel | VerwijderKindregel
) -> Vorm | Geweigerd:
    """V-kindregel: een regel van een subrecept met één ouder, getypt in de ouder; sinds O3a ook
    een regel erbij of eraf.

    Het kind krijgt de wijziging op zijn eigen schaal (``s = koppelgewicht / batch van het kind``;
    in gram: ``waarde / s``); het koppel groeit met wat het kind groeit, zodat de getypte gram in
    deze ouder terugkomt en de rest van de ouder blijft. Ouder en kind komen samen terug.
    """
    from recipes.services.calc.pas_toe import pas_toe

    gevonden = _kind_en_schaal(vorm, w.kind_id)
    if isinstance(gevonden, Geweigerd):
        return gevonden
    koppel, kind, schaal = gevonden
    koppelgewicht = schaal * (kind.batch_g or som.NUL)
    fijn = not isinstance(w, VerwijderKindregel) and w.fijn
    nieuw_kind = pas_toe(kind, _op_kind(w, schaal))
    if isinstance(nieuw_kind, Geweigerd):
        return nieuw_kind
    nieuw_gewicht = schaal * (nieuw_kind.batch_g or som.NUL)
    kinderen = tuple(nieuw_kind if v is kind else v for v in vorm.kinderen)
    met_kind = replace(vorm, kinderen=kinderen)
    if som.zelfde_gram(nieuw_gewicht, koppelgewicht, fijn):
        return met_kind
    return zet_koppel(met_kind, ZetKoppel(koppel.sleutel, "gram", nieuw_gewicht, fijn=fijn))


def nieuwe_kindsleutel(vorm: Vorm, kind_id: int) -> Sleutel | None:
    """De tijdelijke sleutel die ``NieuweKindregel`` in subrecept *kind_id* zou krijgen."""
    from recipes.services.calc.pas_toe import nieuwe_sleutel

    kind = next((v for v in vorm.kinderen if v.recept_id == kind_id), None)
    return nieuwe_sleutel(kind) if kind is not None else None

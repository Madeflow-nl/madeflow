"""Wat het scherm tot R9 stuurt (de hele vorm) vertaald naar de gesloten lijst wijzigingen.

Regel: **het bewaarde getal van de rekenwijze leidt**. In een procentdeeg of variant het
percentage; een regel of koppel zonder percentage maar met gram is "gewicht getypt" (G1, V-variant,
V-sub). In een gramdeeg het gewicht. Regels horen bij elkaar op ingrediënt, in volgorde van
voorkomen (zoals ``schrijf.schrijf_regels``; K19 met regel-id volgt in R9); koppels op subrecept.
Geen omrekening gram -> %: dat doet de tak in ``pas_toe``. Volgorde: weghalen, wijzigen, nieuw
(in invoervolgorde); de meelcontrole geldt voor de eindstand (``pas_toe_reeks``), dus eerst boter
en dan meel, of het enige meel wisselen, lukt.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from django.db.backends.utils import format_number

from recipes.services.calc.pas_toe import som
from recipes.services.calc.pas_toe.stuk import grammen
from recipes.services.calc.pas_toe.vorm import (
    Eenheid,
    Geweigerd,
    KindInfo,
    KoppelVorm,
    NieuweRegel,
    NieuwKoppel,
    RegelVorm,
    VerwijderKoppel,
    VerwijderRegel,
    Vorm,
    Wijziging,
    ZetAantal,
    ZetBatch,
    ZetKoppel,
    ZetPerBatch,
    ZetRegel,
    ZetVerlies,
)
from recipes.services.calc.schrijf import zelfde_getal

GRAM_ZONDER_MEEL = "Een deeg zonder meel kent geen percentages; vul een gewicht in."


@dataclass(frozen=True)
class RegelIn:
    ingredient_id: int
    percentage: Decimal | None
    amount_grams: Decimal | None
    is_flour: bool = False
    is_weekwater: bool = False
    # Het scherm in grammen stuurt per regel ook het percentage dat het zelf uitrekende.
    input_mode: str = "pct"

    def gram_getypt(self) -> bool:
        return self.input_mode == "gram" and self.amount_grams is not None


@dataclass(frozen=True)
class KoppelIn:
    kind_id: int
    rol: str
    percentage: Decimal | None
    amount_grams: Decimal | None


def _leidend(procent: bool, pct: Decimal | None, gram: Decimal | None) -> tuple[Eenheid, Decimal]:
    if procent and pct is not None:
        return "pct", pct
    if gram is None:
        raise ValueError(GRAM_ZONDER_MEEL if not procent else "Vul een percentage of gewicht in.")
    return "gram", gram


def _zelfde(eenheid: Eenheid, oud: Decimal | None, nieuw: Decimal) -> bool:
    """G8 op de afronding van de invoer (gram 0,01, percentage 4 decimalen), niet op de fijnere
    kolom (VOOR_PO 15): stuurt het scherm een bij Nx getypte gram afgerond terug, dan blijft
    de fijne waarde staan."""
    if oud is None:
        return False
    # Zoals de kolommen tot 9 dec afrondden (``format_number``), zodat G8 gelijk blijft.
    cijfers, plaatsen = (9, 4) if eenheid == "pct" else (10, 2)
    return bool(
        format_number(Decimal(str(oud)), cijfers, plaatsen)
        == format_number(Decimal(str(nieuw)), cijfers, plaatsen)
    )


def leeg(percentage: Decimal | None, gram: Decimal | None) -> bool:
    """Een regel of koppel zonder getal: bestaand = geen wijziging, nieuw = het vangnet van nu
    (``opslag``; de motor rekent het tot R7c zoals voorheen)."""
    return percentage is None and gram is None


def _regel(vorm: Vorm, oud: RegelVorm, nieuw: RegelIn) -> Wijziging | None:
    if leeg(nieuw.percentage, nieuw.amount_grams):
        return None
    procent = som.is_procent(vorm)
    if procent and not oud.vast and nieuw.gram_getypt() and nieuw.amount_grams is not None:
        # Scherm in grammen: is de gram veranderd, dan typte de bakker een gewicht (G1/G3);
        # anders leidt het percentage zoals altijd (G4).
        huidig_g = som.gram(grammen(vorm)[oud.sleutel])
        if not _zelfde("gram", huidig_g, nieuw.amount_grams):
            return ZetRegel(oud.sleutel, "gram", nieuw.amount_grams)
    eenheid, waarde = _leidend(procent, nieuw.percentage, nieuw.amount_grams)
    if eenheid == "pct":
        if oud.vast:
            return ZetRegel(oud.sleutel, eenheid, waarde)
        huidig = oud.getal
    elif procent and not oud.vast:
        huidig = som.gram(grammen(vorm)[oud.sleutel])
    else:
        huidig = oud.getal
    return None if _zelfde(eenheid, huidig, waarde) else ZetRegel(oud.sleutel, eenheid, waarde)


def _regels(vorm: Vorm, regels_in: list[RegelIn]) -> list[Wijziging]:
    vrij: dict[int, list[RegelVorm]] = {}
    for r in sorted(vorm.regels, key=lambda r: r.volgorde):
        vrij.setdefault(r.ingredient_id, []).append(r)
    zetten: list[Wijziging] = []
    nieuw: list[Wijziging] = []
    for regel in regels_in:
        kandidaten = vrij.get(regel.ingredient_id)
        if kandidaten:
            wijziging = _regel(vorm, kandidaten.pop(0), regel)
            if wijziging is not None:
                zetten.append(wijziging)
            continue
        if leeg(regel.percentage, regel.amount_grams):
            continue
        pct = None if regel.gram_getypt() else regel.percentage
        eenheid, waarde = _leidend(som.is_procent(vorm), pct, regel.amount_grams)
        nieuw.append(
            NieuweRegel(regel.ingredient_id, eenheid, waarde, regel.is_flour, regel.is_weekwater)
        )
    weg: list[Wijziging] = [VerwijderRegel(r.sleutel) for rijen in vrij.values() for r in rijen]
    return [*weg, *zetten, *nieuw]


def _koppel(vorm: Vorm, oud: KoppelVorm, nieuw: KoppelIn) -> Wijziging | None:
    if som.is_rest(oud) or leeg(nieuw.percentage, nieuw.amount_grams):
        return None
    eenheid, waarde = _leidend(som.is_procent(vorm), nieuw.percentage, nieuw.amount_grams)
    if eenheid == "gram" and som.is_procent(vorm) and not som.koppel_vast(oud):
        huidig: Decimal | None = som.gram(som.koppel_grammen(vorm)[oud.sleutel])
    else:
        huidig = oud.getal
    if eenheid == "pct" and som.koppel_vast(oud):
        return ZetKoppel(oud.sleutel, eenheid, waarde)
    if _zelfde(eenheid, huidig, waarde):
        return None
    return ZetKoppel(oud.sleutel, eenheid, waarde)


def _koppels(
    vorm: Vorm, koppels_in: list[KoppelIn], kinderen: dict[int, KindInfo]
) -> list[Wijziging] | Geweigerd:
    bestaand = {k.kind_id: k for k in vorm.koppels}
    gezien = {k.kind_id for k in koppels_in}
    uit: list[Wijziging] = [
        VerwijderKoppel(k.sleutel) for k in vorm.koppels if k.kind_id not in gezien
    ]
    for koppel in koppels_in:
        oud = bestaand.get(koppel.kind_id)
        if oud is not None:
            wijziging = _koppel(vorm, oud, koppel)
            if wijziging is not None:
                uit.append(wijziging)
            continue
        if leeg(koppel.percentage, koppel.amount_grams):
            continue
        kind = kinderen.get(koppel.kind_id)
        if kind is None:
            return Geweigerd("V-sub", "Dit subrecept hoort niet bij deze bakkerij.")
        eenheid, waarde = _leidend(som.is_procent(vorm), koppel.percentage, koppel.amount_grams)
        uit.append(NieuwKoppel(koppel.kind_id, koppel.rol, eenheid, waarde, kind))
    return uit


def wijzigingen_uit_invoer(
    vorm: Vorm,
    regels_in: list[RegelIn],
    koppels_in: list[KoppelIn],
    kinderen: dict[int, KindInfo] | None = None,
) -> list[Wijziging] | Geweigerd:
    """De wijzigingen die van *vorm* de invoer maken; leeg als er niets verandert (G8).

    ``kinderen``: ``lezen.kind_info`` per nieuw subrecept (een onbekend kind wordt geweigerd).
    """
    try:
        regels = _regels(vorm, regels_in)
        koppels = _koppels(vorm, koppels_in, kinderen or {})
    except ValueError as fout:
        return Geweigerd("V-gram", str(fout))
    if isinstance(koppels, Geweigerd):
        return koppels
    return [*regels, *koppels]


def wijzigingen_uit_kindregels(vorm: Vorm, regels_in: list[RegelIn]) -> list[Wijziging] | Geweigerd:
    """De wijzigingen op de eigen regels van een subrecept (``modified_child_recipes``); zijn
    koppels blijven buiten beeld. Leeg als er niets verandert (G8)."""
    try:
        return _regels(vorm, regels_in)
    except ValueError as fout:
        return Geweigerd("V-gram", str(fout))


@dataclass(frozen=True)
class ProductieIn:
    """De productievelden van het scherm; ``None`` = niet meegestuurd. ``*_standaard``: het
    verliesveld kwam leeg mee = volgt de standaard van de bakkerij (R12a, "Volg standaard")."""

    aantal: int | None = None
    productieverlies: Decimal | None = None
    bakverlies: Decimal | None = None
    per_batch: bool | None = None
    productieverlies_standaard: bool = False
    bakverlies_standaard: bool = False
    # Het batchgewicht in gram (R16d, G5: alles naar rato); per batch volgt het stuk (V-batch).
    batch: Decimal | None = None


def _zelfde_recept(veld: str, oud: Decimal | None, nieuw: Decimal | None) -> bool:
    from recipes.models import Recipe

    return zelfde_getal(Recipe, veld, oud, nieuw)


def _verlies(oud: Decimal | None, nieuw: Decimal | None, standaard: bool) -> Decimal | None:
    """Volg standaard (R12a): een leeg meegestuurd verlies wordt ``None`` (de standaard van de
    bakkerij); niet meegestuurd blijft het oude."""
    if standaard:
        return None
    return oud if nieuw is None else nieuw


def wijzigingen_uit_productie(vorm: Vorm, productie: ProductieIn) -> list[Wijziging]:
    """De wijzigingen die van *vorm* de productie-invoer maken, in de volgorde per batch,
    verlies, aantal, batch (een meegestuurde batch is wat er na een nieuw aantal staat). Alles
    wordt vergeleken met *vorm* zoals hij binnenkwam, niet met de tussenstand.

    Het stuksgewicht is geen invoer (R16e): het volgt uit batch, aantal en verlies (G5, V-batch).
    """
    uit: list[Wijziging] = []
    per_batch = vorm.per_batch if productie.per_batch is None else productie.per_batch
    if per_batch != vorm.per_batch:
        uit.append(ZetPerBatch(per_batch))
    productieverlies = _verlies(
        vorm.productieverlies, productie.productieverlies, productie.productieverlies_standaard
    )
    bakverlies = _verlies(vorm.bakverlies, productie.bakverlies, productie.bakverlies_standaard)
    if not (
        _zelfde_recept("production_loss", vorm.productieverlies, productieverlies)
        and _zelfde_recept("bake_loss", vorm.bakverlies, bakverlies)
    ):
        uit.append(ZetVerlies(productieverlies, bakverlies))
    if productie.aantal is not None and productie.aantal != vorm.aantal:
        uit.append(ZetAantal(productie.aantal))
    if productie.batch is not None and not som.zelfde_batch(vorm.batch_g, productie.batch):
        uit.append(ZetBatch(productie.batch))
    return uit

"""Slimme controle: alleen een vraag aan de bakker als een prijs of gewicht onlogisch is.

Normale regels lopen vanzelf door (besluit 3 dec 2026); een uitschieter wacht op een tik. Er is
geen eigen opslag: wat "bekend" is staat in ``IngredientChangeLog`` (goedgekeurde prijzen) en in
de bevestigde leveringen (gewichten). De sleutel van een vraag bevat de waarde zelf, dus een
antwoord vervalt vanzelf als de regel daarna nog wijzigt.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Q

from recipes.models import Ingredient, IngredientChangeLog
from recipes.services.recipe_import.units import to_grams
from sourcing.models import Leveringsregel, LeveringStatus, RegelSoort
from sourcing.services.kostprijs import (
    MAX_KILOPRIJS,
    Voorstel,
    bereken_voorstellen,
    mag_overschrijven,
)

# Nagespeeld op 123 prijzen en 189 gewichten van 2026: ongeveer 8 en 0 vragen per jaar.
PRIJS_MARGE = Decimal("0.15")
GEWICHT_FACTOR = Decimal("5")
_GELIJK = Decimal("0.005")
_HALVE_CENT = Decimal("0.005")
_BTW_HOOG = Decimal("1.21")
_BTW_LAAG = Decimal("1.09")

KLOPT = "klopt"
OUD = "oud"
BTW = "btw"


@dataclass(frozen=True)
class Vraag:
    """Eén vraag bij één regel; ``opties`` zijn (waarde, knoptekst), de eerste is de hoofdknop."""

    sleutel: str
    regel_id: int
    levering_id: int
    ingredient_id: int
    titel: str
    uitleg: str
    opties: tuple[tuple[str, str], ...]

    def als_dict(self) -> dict[str, object]:
        return {
            "sleutel": self.sleutel,
            "regel_id": self.regel_id,
            "titel": self.titel,
            "uitleg": self.uitleg,
            "opties": [{"waarde": w, "label": label} for w, label in self.opties],
        }


@dataclass
class _Bekend:
    """Geaccepteerde kiloprijzen van één ingrediënt, oudste eerst."""

    prijzen: list[Decimal] = field(default_factory=list)
    per_leverancier: dict[str, Decimal] = field(default_factory=dict)
    laatste_log: IngredientChangeLog | None = None


def _euro(bedrag: Decimal) -> str:
    return f"€ {bedrag.quantize(Decimal('0.01'))}".replace(".", ",")


def _kg(gram: Decimal) -> str:
    kg = (gram / 1000).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP).normalize()
    return f"{kg:f}".replace(".", ",")


def _bijna(a: Decimal, b: Decimal, marge: Decimal) -> bool:
    return b > 0 and abs(a / b - 1) <= marge


def _bekende_prijzen(ingredienten: Iterable[Ingredient]) -> dict[int, _Bekend]:
    """Alle prijzen die nog gelden als normaal, in één query.

    Past de bakker de prijs met de hand aan, dan begint het geheugen opnieuw: een foute prijs
    die hij net corrigeerde mag de volgende keer niet als bekend doorlopen.
    """
    per_id = {ingredient.pk: ingredient for ingredient in ingredienten}
    bekend = {pk: _Bekend() for pk in per_id}
    huidig: dict[int, Decimal] = {}
    # Leveringen tegen een prijs van vóór het spoor: die prijs volgt uit de eerstvolgende wijziging.
    zonder_prijs: dict[int, set[str]] = {pk: set() for pk in per_id}
    logs = (
        IngredientChangeLog.objects.filter(ingredient_id__in=per_id)
        .filter(Q(changes__has_key="cost_per_kg") | Q(changes__has_key="herkomst"))
        .order_by("created_at", "pk")
    )
    for log in logs:
        pk = log.ingredient_id
        stand = bekend[pk]
        stand.laatste_log = log
        herkomst = log.changes.get("herkomst")
        wijziging = log.changes.get("cost_per_kg")
        if isinstance(wijziging, dict):
            oud = _prijs(wijziging.get("old"))
            if oud is not None:
                stand.per_leverancier.update(dict.fromkeys(zonder_prijs[pk], oud))
            zonder_prijs[pk].clear()
            if not herkomst:
                stand.prijzen.clear()
                stand.per_leverancier.clear()
            elif oud is not None and not stand.prijzen:
                # De prijs van vóór het spoor hoort ook bij wat normaal is.
                stand.prijzen.append(oud)
            nieuw = _prijs(wijziging.get("new"))
            huidig.pop(pk, None)
            if nieuw is not None:
                huidig[pk] = nieuw
                stand.prijzen.append(nieuw)
        leverancier = herkomst.get("leverancier") if herkomst else ""
        if leverancier and pk in huidig:
            stand.per_leverancier[leverancier] = huidig[pk]
        elif leverancier:
            zonder_prijs[pk].add(leverancier)
    for pk, ingredient in per_id.items():
        if ingredient.cost_per_kg:
            bekend[pk].prijzen.append(ingredient.cost_per_kg)
            bekend[pk].per_leverancier.update(
                dict.fromkeys(zonder_prijs[pk], ingredient.cost_per_kg)
            )
    return bekend


def _prijs(ruw: object) -> Decimal | None:
    """Een gelogde prijs; leeg en 0,00 zijn geen prijs om mee te vergelijken."""
    prijs = Decimal(str(ruw)) if ruw else Decimal("0")
    return prijs if prijs > 0 else None


def _is_met_btw(nieuw: Decimal, oud: Decimal, btw: Decimal) -> bool:
    """Beide kiloprijzen zijn op centen afgerond; bij goedkoop meel is dat meer dan een half procent."""
    return abs(nieuw - oud * btw) <= max(oud * btw * _GELIJK, _HALVE_CENT * (1 + btw))


def _lijkt_incl_btw(voorstel: Voorstel, bekend: _Bekend) -> Decimal | None:
    """De bekende prijs waar deze precies 21% of 9% boven ligt, anders ``None``.

    9% alleen tegen dezelfde leverancier: tussen twee molens is 9% verschil heel gewoon.
    """
    for prijs in reversed(bekend.prijzen):
        if _is_met_btw(voorstel.prijs, prijs, _BTW_HOOG):
            return prijs
    supplier = voorstel.regel.levering.supplier
    vorige = bekend.per_leverancier.get(supplier.name) if supplier else None
    if vorige is not None and _is_met_btw(voorstel.prijs, vorige, _BTW_LAAG):
        return vorige
    return None


def _prijssleutel(voorstel: Voorstel) -> str:
    return f"prijs:{voorstel.regel.pk}:{voorstel.regel.ingredient_id}:{voorstel.prijs}"


ONZEKER = "onzeker"
STRENG = "streng"
BEDRAG = "bedrag"


def _al_bekend(voorstel: Voorstel, bekend: _Bekend, *, rond: bool, twijfel: str) -> bool:
    """Hoeft deze prijs geen vraag te zijn?

    Bij twijfel (welke levering, of het bedrag op de bon) en bij een factuur die niet optelt telt
    alleen de huidige kostprijs als bekend; een eerdere prijs kan juist de fout zijn. Staan er
    andere prijzen op de factuur (``STRENG``), dan alleen als de huidige ook van deze levering kwam.
    """
    nieuw = voorstel.prijs
    huidig = voorstel.regel.ingredient.cost_per_kg if voorstel.regel.ingredient else None
    is_huidig = bool(huidig) and _bijna(nieuw, huidig or Decimal("0"), _GELIJK)
    if twijfel == STRENG:
        herkomst = bekend.laatste_log.changes.get("herkomst") if bekend.laatste_log else None
        if not isinstance(herkomst, dict):
            return False
        return is_huidig and herkomst.get("levering_id") == voorstel.regel.levering_id
    if twijfel or not rond:
        return is_huidig
    if nieuw > MAX_KILOPRIJS and not bekend.prijzen:
        return True  # saffraan: geen vergelijking en ook geen kostprijs
    return any(_bijna(nieuw, prijs, _GELIJK) for prijs in bekend.prijzen)


_UITLEG_TWIJFEL = {
    ONZEKER: "Niet zeker bij welke levering deze prijs hoort. Is dit de nieuwste prijs?",
    STRENG: "Op de factuur staan meer prijzen hiervoor. Is dit de nieuwste prijs?",
    BEDRAG: "Het bedrag op de bon past niet bij prijs keer gewicht: korting, of een ander "
    "gewicht? Is dit de nieuwe kiloprijs?",
}


def _uitleg_en_knoppen(
    voorstel: Voorstel, oud: Decimal | None, btw_van: Decimal | None, *, rond: bool, twijfel: str
) -> tuple[str, tuple[tuple[str, str], ...]]:
    """De uitleg onder de vraag en de knoppen, in volgorde van wat het zwaarst weegt."""
    nieuw = voorstel.prijs
    ingredient = voorstel.regel.ingredient
    huidig = ingredient.cost_per_kg if ingredient else None
    houden = (OUD, "Oude prijs houden" if oud is not None else "Niet overnemen")
    opties: tuple[tuple[str, str], ...] = ((KLOPT, "Prijs klopt"), houden)
    if nieuw > MAX_KILOPRIJS:
        uitleg = "Deze kiloprijs kan bijna niet. Controleer het gewicht en de prijs."
        opties = (houden,)
    elif twijfel:
        # Vóór de btw-vraag, en met knoppen die zeggen wat ze doen: "Prijs klopt" leest bij een
        # oudere factuurprijs als "ja, die factuur klopt" en zette de kostprijs dan terug.
        uitleg = _UITLEG_TWIJFEL[twijfel]
        houdt = f"Nee, {_euro(huidig)} houden" if huidig else None
        opties = ((KLOPT, f"Ja, {_euro(nieuw)} is de nieuwste prijs"), (OUD, houdt or houden[1]))
        if btw_van is not None:
            opties += ((BTW, "Dit is inclusief btw"),)
    elif btw_van is not None:
        uitleg = "Is deze prijs inclusief btw?"
        opties = ((BTW, "Ja, inclusief btw"), (KLOPT, "Nee, prijs klopt"))
    else:
        uitleg = "Klopt deze prijs?" if rond else "De factuur rekent niet rond. Klopt deze prijs?"
    return uitleg, opties


def _prijsvraag(
    voorstel: Voorstel, bekend: _Bekend, *, rond: bool, twijfel: str = ""
) -> Vraag | None:
    ingredient = voorstel.regel.ingredient
    if ingredient is None:
        return None
    nieuw = voorstel.prijs
    if _al_bekend(voorstel, bekend, rond=rond, twijfel=twijfel):
        return None
    btw_van = _lijkt_incl_btw(voorstel, bekend)
    normaal = not bekend.prijzen or any(_bijna(nieuw, p, PRIJS_MARGE) for p in bekend.prijzen)
    if rond and normaal and btw_van is None and not twijfel:
        return None

    oud = btw_van or (bekend.prijzen[-1] if bekend.prijzen else None)
    if oud is None:
        titel = f"{ingredient.name}: eerste prijs {_euro(nieuw)} per kilo"
    else:
        pct = abs((nieuw / oud - 1) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        richting = "duurder" if nieuw > oud else "goedkoper"
        titel = f"{ingredient.name} is {pct}% {richting}: {_euro(oud)} → {_euro(nieuw)} per kilo"
    uitleg, opties = _uitleg_en_knoppen(voorstel, oud, btw_van, rond=rond, twijfel=twijfel)
    return Vraag(
        sleutel=_prijssleutel(voorstel),
        regel_id=voorstel.regel.pk,
        levering_id=voorstel.regel.levering_id,
        ingredient_id=ingredient.pk,
        titel=titel,
        uitleg=uitleg,
        opties=opties,
    )


def prijsvragen(
    regels: Iterable[Leveringsregel],
    *,
    ook_concept: bool = False,
    rond: bool = True,
    onzeker: Mapping[int, bool] | None = None,
) -> list[Vraag]:
    """De onlogische kiloprijzen in deze regels; leeg = alles loopt vanzelf door.

    ``rond=False`` (een factuur die niet optelt): elke prijs die niet de huidige is, is een vraag.
    ``onzeker``: leveringsregels waarvan niet vaststaat dat de factuurprijs erbij hoort
    (``factuur_match.onzekere_koppelingen``); alleen de nieuwste levering daarvan telt en vraagt het.
    Een prijs die toch niet geschreven zou worden (oudere bon, bewuste 0,00) geeft geen vraag.
    """
    regels = list(regels)
    onzeker = onzeker or {}
    ouder = oudere_onzekere(regels, onzeker)
    voorstellen = [
        v
        for v in bereken_voorstellen(regels, ook_concept=ook_concept, ook_te_hoog=True)
        if (v.regel.levering_id, v.regel.ingredient_id) not in ouder
    ]
    ingredienten = {v.regel.ingredient_id: v.regel.ingredient for v in voorstellen}
    bekend = _bekende_prijzen([i for i in ingredienten.values() if i is not None])
    twijfel: dict[int | None, str] = {}
    for regel in regels:
        if regel.pk in onzeker and twijfel.get(regel.ingredient_id) != STRENG:
            twijfel[regel.ingredient_id] = STRENG if onzeker[regel.pk] else ONZEKER
    vragen: list[Vraag] = []
    for voorstel in voorstellen:
        ingredient = voorstel.regel.ingredient
        if ingredient is None:
            continue
        stand = bekend[ingredient.pk]
        soort = twijfel.get(ingredient.pk, "")
        if soort == ONZEKER and not ingredient.cost_per_kg:
            soort = ""  # een eerste prijs zet niets terug
        vraag = _prijsvraag(
            voorstel,
            stand,
            rond=rond,
            twijfel=soort or (BEDRAG if voorstel.bedrag_wijkt_af else ""),
        )
        datum = voorstel.regel.levering.leveringsdatum
        if vraag and mag_overschrijven(ingredient, datum, stand.laatste_log):
            vragen.append(vraag)
    return vragen


def oudere_onzekere(
    regels: Iterable[Leveringsregel], onzeker: Collection[int]
) -> set[tuple[int, int]]:
    """(levering, ingrediënt) die vervalt: van een onzeker ingrediënt telt alleen de nieuwste."""
    regels = list(regels)
    twijfel = {regel.ingredient_id for regel in regels if regel.pk in onzeker}
    nieuwste: dict[int, tuple[int, int]] = {}
    uit: set[tuple[int, int]] = set()
    for voorstel in bereken_voorstellen(regels):
        ingredient_id = voorstel.regel.ingredient_id
        if ingredient_id is None or ingredient_id not in twijfel:
            continue
        if ingredient_id in nieuwste:
            uit.add(nieuwste[ingredient_id])
        nieuwste[ingredient_id] = (voorstel.regel.levering_id, ingredient_id)
    return uit


def _gram(netto: Decimal | None, hoeveelheid: Decimal | None, eenheid: str) -> Decimal | None:
    if netto is not None and netto > 0:
        return netto
    # Nooit to_grams(""): dat valt terug op grammen.
    return to_grams(hoeveelheid, eenheid).grams if eenheid.strip() else None


def gewichtsvragen(regels: Iterable[Leveringsregel], *, max_gram: Decimal) -> list[Vraag]:
    """Regels die meer dan ``GEWICHT_FACTOR`` zwaarder of lichter zijn dan ooit geleverd.

    Boven ``max_gram`` houdt de grens van de bevestiging de regel al tegen; geen dubbele vraag.
    """
    gewogen = [
        (regel, gram)
        for regel in regels
        if regel.regel_soort == RegelSoort.PRODUCT
        and regel.ingredient is not None
        and (gram := _gram(regel.netto_gewicht_g, regel.hoeveelheid, regel.eenheid))
        and gram <= max_gram
    ]
    if not gewogen:
        return []
    eerder: dict[int, list[Decimal]] = {}
    for ingredient_id, netto, hoeveelheid, eenheid in Leveringsregel.objects.filter(
        levering__tenant_id=gewogen[0][0].levering.tenant_id,
        levering__status=LeveringStatus.BEVESTIGD,
        regel_soort=RegelSoort.PRODUCT,
        ingredient_id__in={regel.ingredient_id for regel, _g in gewogen},
    ).values_list("ingredient_id", "netto_gewicht_g", "hoeveelheid", "eenheid"):
        gram = _gram(netto, hoeveelheid, eenheid)
        if gram and ingredient_id is not None:
            eerder.setdefault(ingredient_id, []).append(gram)

    vragen: list[Vraag] = []
    for regel, gram in gewogen:
        historie = eerder.get(regel.ingredient_id or 0)
        if not historie or regel.ingredient is None:
            continue
        laagste, hoogste = min(historie), max(historie)
        if laagste / GEWICHT_FACTOR <= gram <= hoogste * GEWICHT_FACTOR:
            continue
        anders = _kg(laagste) if laagste == hoogste else f"{_kg(laagste)} tot {_kg(hoogste)}"
        richting = "zwaarder" if gram > hoogste else "lichter"
        vragen.append(
            Vraag(
                sleutel=f"gewicht:{regel.pk}:{regel.ingredient.pk}:{gram.normalize():f}",
                regel_id=regel.pk,
                levering_id=regel.levering_id,
                ingredient_id=regel.ingredient.pk,
                titel=f"{regel.ingredient.name}: {_kg(gram)} kg is veel {richting} dan anders "
                f"({anders} kg)",
                uitleg="Klopt dit gewicht? Zo niet, kies Wijzig bij de regel.",
                opties=((KLOPT, "Gewicht klopt"),),
            )
        )
    return vragen


def onbeantwoord(vragen: Iterable[Vraag], antwoorden: Mapping[str, str]) -> list[Vraag]:
    """De vragen zonder een antwoord dat bij de knoppen van die vraag hoort."""
    return [
        vraag
        for vraag in vragen
        if antwoorden.get(vraag.sleutel) not in {waarde for waarde, _label in vraag.opties}
    ]


def verwerk_btw(
    regels: list[Leveringsregel], antwoorden: Mapping[str, str]
) -> set[tuple[int, int]]:
    """Zet "inclusief btw" op de regels waar dat het antwoord was.

    Kijkt naar de prijs zelf en niet naar de vragen van dit moment: verdwijnt de vraag omdat een
    andere bon de prijs intussen normaal maakte, dan geldt wat de bakker tikte nog steeds.
    Geeft (levering, ingrediënt) terug waarvan de oude kostprijs blijft staan ("oud" en "btw").
    """
    # audit: geen gebruikersactie - de aanroeper logt de antwoorden.
    keuzes = {
        (v.regel.levering_id, v.regel.ingredient_id or 0): antwoorden.get(_prijssleutel(v))
        for v in bereken_voorstellen(regels, ook_concept=True)
    }
    for regel in regels:
        keuze = keuzes.get((regel.levering_id, regel.ingredient_id or 0))
        if keuze == BTW and regel.inkoopprijs is not None:
            regel.prijs_incl_btw = True
            regel.save(update_fields=["prijs_incl_btw"])
    return {paar for paar, keuze in keuzes.items() if keuze in (OUD, BTW)}

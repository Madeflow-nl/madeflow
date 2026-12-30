"""Wat de bakker typt, als lijst wijzigingen door ``pas_toe`` (COMMIT_R9b1, ADR-0028, plan P4/P5).

Het scherm stuurt per getypt veld één wijziging ``{veld, sleutel, waarde, eenheid}`` (blur/Enter);
de server past ze in volgorde toe op de live vorm en rekent. Sleutel = het regel-id (een koppel:
het koppel-id); een nieuwe regel krijgt van het scherm een tijdelijke sleutel ``nieuw-<n>`` die
een latere wijziging in dezelfde lijst kan gebruiken. Sinds R9c ook een regel van een subrecept
met één ouder (``kindregel``, ``ZetKindregel``; het subrecept komt alleen mee als het gewijzigd
is) en een subrecept weghalen (``verwijder_koppel``); sinds R9d een subrecept erbij
(``nieuw_koppel``). Geen eigen rekenregels: elk veld wordt een
wijziging uit de gesloten lijst (``calc/pas_toe/vorm.py``), de tak rekent.

- ``vorm_na_getypt``: de vorm na de lijst (nog niet geschreven); controleert opnieuw dat elke
  sleutel bij dit recept hoort en elk ingrediënt bij deze bakkerij (fail-closed, naast de
  serializer).
- ``voorbeeld_getypt``: het rekenblad zonder te schrijven (de vorm als stand, R14d); een oude gram
  naast een percentage gaat de teruggedraaide weg, zoals het voorbeeld met de oude invoer.
- ``sla_getypt_op``: hetzelfde, bewaard met ``schrijf_vorm``; een lege lijst schrijft niets (G8).
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.translation import gettext as _

from core.services.activity_log import geen_audit, log_activity
from recipes.constants import ComponentRole, IngredientCategory, Rekenwijze
from recipes.models import Ingredient, Recipe
from recipes.services.calc.pas_toe import nieuwe_sleutel, pas_toe, som
from recipes.services.calc.pas_toe.vorm import (
    Eenheid,
    Geweigerd,
    NieuweKindregel,
    NieuweRegel,
    NieuwKoppel,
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
    ZetVerlies,
    ZetVolgorde,
    ZetWeekwater,
)

if TYPE_CHECKING:
    from core.models import Tenant

# Velden die de productie raken (aantal, verlies, batch, per batch); de rest raakt regels/koppels.
# Het basisdeeg van een variant is de batch zolang de variant geen extra's heeft; met een eigen regel
# of subrecept raakt het ook die (``_raakt_structuur``).
PRODUCTIEVELDEN = frozenset(
    {"batch", "basisdeeg", "aantal", "productieverlies", "bakverlies", "per_batch"}
)
NIET_EENDUIDIG = "Dit deeg is niet eenduidig; zet eerst de rekenwijze vast."


@dataclass(frozen=True)
class Toegepast:
    """De vorm vóór en na de lijst; ``alleen_recept``: regels en koppels blijven staan (zoals een
    productieopslag in een deeg met meel, R6f); ``productie``: er zat een productieveld in."""

    begin: Vorm
    vorm: Vorm
    alleen_recept: bool
    productie: bool


def _ongeldig() -> ValidationError:
    return ValidationError(_("Ongeldige invoer."))


def _getal(g: dict[str, Any]) -> tuple[Eenheid, Decimal]:
    waarde = Decimal(g["waarde"])
    if g["eenheid"] == "pct":
        return "pct", waarde
    return "gram", waarde * 1000 if g["eenheid"] == "kg" else waarde


def _fijn(g: dict[str, Any]) -> bool:
    """Getypt bij N keer het recept (de serializer deelde door N): bewaren op 0,0001 g."""
    return bool(g.get("fijn"))


def _regel(vorm: Vorm, sleutel: str, nieuw: dict[str, Sleutel]) -> Sleutel:
    """Het regel-id als het een regel van deze vorm is, of de tijdelijke sleutel van een regel die
    eerder in deze lijst is toegevoegd."""
    gevonden: Sleutel | None = nieuw.get(sleutel)
    if gevonden is None and sleutel.isdigit():
        gevonden = int(sleutel)
    if gevonden is None or gevonden not in {r.sleutel for r in vorm.regels}:
        raise _ongeldig()
    return gevonden


def _koppel(vorm: Vorm, sleutel: str) -> Sleutel:
    koppel = next((k for k in vorm.koppels if str(k.sleutel) == sleutel), None)
    if koppel is None or not sleutel.isdigit():
        raise _ongeldig()
    return koppel.sleutel


# Velden die een regel van een subrecept kunnen raken (met ``kind``).
KINDVELDEN = frozenset(
    {"kindregel", "nieuwe_kindregel", "verwijder_kindregel", "weekwater", "volgorde", "wissel"}
)


def kinderen_van(getypt: list[dict[str, Any]]) -> list[int]:
    """De subrecepten die de lijst wijzigt (``kindregel``, en weekwater of volgorde met ``kind``),
    voor de keuze per gedeeld subrecept."""
    return sorted({int(g["kind"]) for g in getypt if g["veld"] in KINDVELDEN and g.get("kind")})


def _kenmerk(
    vorm: Vorm, g: dict[str, Any], nieuw: dict[str, Sleutel], ingredienten: dict[int, Any]
) -> Wijziging:
    """Weekwater, volgorde (O1) of een ander ingrediënt (O2a): op een regel van het recept, of met
    ``kind`` op een regel van dat subrecept (dat in ``vorm.kinderen`` moet staan; anders
    ongeldig). Het ingrediënt hoort bij deze bakkerij (``ingredienten``)."""
    if g.get("kind"):
        kind = next((k for k in vorm.kinderen if k.recept_id == g["kind"]), None)
        if kind is None:
            raise _ongeldig()
        # Ook een regel die eerder in deze lijst in dat kind kwam (weekwater op een nieuwe regel,
        # koude blik 7f7b4953d, M4).
        sleutel: Sleutel = _kindsleutel(kind, g, nieuw)
    else:
        sleutel = _regel(vorm, g["sleutel"], nieuw)
    if g["veld"] == "wissel":
        ingredient = ingredienten.get(g["ingredient"])
        if ingredient is None:
            raise _ongeldig()
        meel = ingredient.category == IngredientCategory.BLOEM
        return ZetIngredient(sleutel, ingredient.pk, meel, g.get("kind"))
    if g["veld"] == "weekwater":
        return ZetWeekwater(sleutel, bool(g["waarde"]), g.get("kind"))
    return ZetVolgorde(sleutel, int(g["waarde"]), g.get("kind"))


def _kind_vorm(vorm: Vorm, g: dict[str, Any]) -> Vorm:
    """Het subrecept van een kind-wijziging (``vorm.kinderen``), of ongeldig. Zonder gewicht in
    deze ouder weigert de tak met zijn eigen melding (geen terugval meer, O3a)."""
    kind = next((k for k in vorm.kinderen if k.recept_id == g.get("kind")), None)
    if kind is None and any(k.kind_id == g.get("kind") and k.ouders > 1 for k in vorm.koppels):
        from recipes.services.calc.pas_toe.subrecept import GEDEELD

        raise ValidationError(GEDEELD)
    if kind is None:
        raise _ongeldig()
    return kind


def _kindsleutel(kind: Vorm, g: dict[str, Any], nieuw: dict[str, Sleutel]) -> Sleutel:
    """Een regel van *kind*: zijn regel-id, of de tijdelijke sleutel van een regel die eerder in
    deze lijst in dat kind is toegevoegd (``nieuwe_kindregel``)."""
    sleutel: Sleutel | None = nieuw.get(f"kind:{kind.recept_id}:{g['sleutel']}")
    if sleutel is None and g["sleutel"].isdigit():
        sleutel = int(g["sleutel"])
    if sleutel is None or sleutel not in {r.sleutel for r in kind.regels}:
        raise _ongeldig()
    return sleutel


def _kindregel(
    vorm: Vorm, g: dict[str, Any], nieuw: dict[str, Sleutel], ingredienten: dict[int, Any]
) -> Wijziging:
    """Een regel van een subrecept met één ouder (``vorm.kinderen``): getypt, erbij of eraf."""
    from recipes.services.calc.pas_toe.subrecept import nieuwe_kindsleutel

    kind = _kind_vorm(vorm, g)
    if g["veld"] == "nieuwe_kindregel":
        ingredient = ingredienten.get(g["ingredient"])
        plek = f"kind:{kind.recept_id}:{g['sleutel']}"
        sleutel = nieuwe_kindsleutel(vorm, kind.recept_id)
        if ingredient is None or plek in nieuw or sleutel is None:
            raise _ongeldig()
        nieuw[plek] = sleutel
        meel = ingredient.category == IngredientCategory.BLOEM
        return NieuweKindregel(kind.recept_id, ingredient.pk, *_getal(g), meel, _fijn(g))
    if g["veld"] == "verwijder_kindregel":
        return VerwijderKindregel(kind.recept_id, _kindsleutel(kind, g, nieuw))
    return ZetKindregel(kind.recept_id, _kindsleutel(kind, g, nieuw), *_getal(g), fijn=_fijn(g))


def _nieuw_koppel(
    vorm: Vorm, g: dict[str, Any], nieuw: dict[str, Sleutel], kinderen: dict[int, Recipe]
) -> Wijziging:
    """Een subrecept erbij als voorbereiding (R9d; de kiezer van het scherm koppelt alleen een
    voorbereiding), met zijn eerste getypte gewicht. Dezelfde tijdelijke sleutel nog eens is het
    gewicht van dat nieuwe koppel opnieuw typen. Een kind van een andere bakkerij of dat al in
    dit recept zit is ongeldig; een kring weigert de tak (V-sub)."""
    from recipes.services.calc.pas_toe.lezen import kind_info

    eerder = nieuw.get(f"koppel:{g['sleutel']}")
    if eerder is not None:
        return ZetKoppel(eerder, *_getal(g), fijn=_fijn(g))
    kind = kinderen.get(g["kind"])
    if kind is None or any(k.kind_id == kind.pk for k in vorm.koppels):
        raise _ongeldig()
    nieuw[f"koppel:{g['sleutel']}"] = nieuwe_sleutel(vorm)
    return NieuwKoppel(
        kind.pk, ComponentRole.VOORBEREIDING, *_getal(g), kind=kind_info(kind), fijn=_fijn(g)
    )


def _wijziging(
    vorm: Vorm,
    g: dict[str, Any],
    nieuw: dict[str, Sleutel],
    ingredienten: dict[int, Any],
    kinderen: dict[int, Recipe] | None = None,
) -> Wijziging:
    """Eén getypt veld als wijziging uit de gesloten lijst (P4)."""
    veld, sleutel = g["veld"], g["sleutel"]
    if veld == "regel":
        return ZetRegel(_regel(vorm, sleutel, nieuw), *_getal(g), fijn=_fijn(g))
    if veld in ("kindregel", "nieuwe_kindregel", "verwijder_kindregel"):
        return _kindregel(vorm, g, nieuw, ingredienten)
    if veld == "verwijder_regel":
        return VerwijderRegel(_regel(vorm, sleutel, nieuw))
    if veld == "nieuwe_regel":
        ingredient = ingredienten.get(g["ingredient"])
        if ingredient is None or sleutel in nieuw:
            raise _ongeldig()
        nieuw[sleutel] = nieuwe_sleutel(vorm)
        meel = ingredient.category == IngredientCategory.BLOEM
        return NieuweRegel(ingredient.pk, *_getal(g), is_flour=meel, fijn=_fijn(g))
    if veld == "koppel":
        return ZetKoppel(_koppel(vorm, sleutel), *_getal(g), fijn=_fijn(g))
    if veld == "nieuw_koppel":
        return _nieuw_koppel(vorm, g, nieuw, kinderen or {})
    if veld == "verwijder_koppel":
        return VerwijderKoppel(_koppel(vorm, sleutel))
    if veld == "batch":
        return ZetBatch(_getal(g)[1])
    if veld == "basisdeeg":
        return ZetBasisdeeg(_getal(g)[1])
    if veld == "aantal":
        return ZetAantal(int(g["waarde"]))
    if veld == "productieverlies":
        return ZetVerlies(g["waarde"], vorm.bakverlies)
    if veld == "bakverlies":
        return ZetVerlies(vorm.productieverlies, g["waarde"])
    if veld == "per_batch":
        return ZetPerBatch(bool(g["waarde"]))
    if veld in KINDVELDEN - {"kindregel", "nieuwe_kindregel", "verwijder_kindregel"}:
        return _kenmerk(vorm, g, nieuw, ingredienten)
    raise _ongeldig()


def _begin(recept: Recipe, *, met_kinderen: bool = False, ook_gedeeld: bool = False) -> Vorm:
    """De vorm om op te beginnen: ``lees_vorm`` (een lege rekenwijze afgeleid als het deeg
    eenduidig is, een lege batch gevuld met wat het scherm toont).

    Raises:
        ValidationError: het deeg is niet eenduidig (G1, eigenaar R7c).
    """
    from recipes.services.calc.pas_toe.opslag import NietEenduidig
    from recipes.services.calc.pas_toe.productie import lees_vorm

    try:
        return lees_vorm(recept, met_kinderen=met_kinderen, ook_gedeeld=ook_gedeeld)
    except NietEenduidig:
        if recept.recipe_ingredients.exists() or recept.components.exists():
            raise ValidationError(NIET_EENDUIDIG) from None
    # Een leeg recept zonder rekenwijze: een leeg vel (``recept_leeg_vel``) begint in gram.
    from recipes.services.calc.pas_toe.lezen import vorm_van

    return vorm_van(recept, rekenwijze=Rekenwijze.GRAM)


def _geleende_batch(vorm: Vorm) -> tuple[Vorm, frozenset[int]]:
    """Een procentsubrecept zonder eigen batch rekent bij een kindregel op zijn gewicht in deze
    ouder (schaal 1, zoals het scherm het toont); die batch gaat niet mee naar de schrijver, het
    subrecept houdt hem leeg (geen bestaand recept krijgt een batch die de bakker niet typte)."""
    grammen = som.koppel_grammen(vorm)
    gewicht = {k.kind_id: grammen.get(k.sleutel) or som.NUL for k in vorm.koppels}
    geleend = frozenset(
        k.recept_id
        for k in vorm.kinderen
        if not k.batch_g
        and k.rekenwijze == Rekenwijze.PCT
        and gewicht.get(k.recept_id, som.NUL) > 0
    )
    kinderen = tuple(
        replace(k, batch_g=som.gram(gewicht[k.recept_id])) if k.recept_id in geleend else k
        for k in vorm.kinderen
    )
    return replace(vorm, kinderen=kinderen), geleend


def _nieuwe_kinderen(recept: Recipe, getypt: list[dict[str, Any]]) -> dict[int, Recipe]:
    """De subrecepten van ``nieuw_koppel`` in de lijst, alleen van deze bakkerij en actief."""
    ids = {g["kind"] for g in getypt if g["veld"] == "nieuw_koppel"}
    if not ids:
        return {}
    return dict(
        Recipe.objects.filter(tenant_id=recept.tenant_id, is_active=True, pk__in=ids).in_bulk()
    )


def _met_nieuwe_kinderen(
    vorm: Vorm, getypt: list[dict[str, Any]], kindrecepten: dict[int, Recipe]
) -> Vorm:
    """Een subrecept dat deze lijst koppelt (``nieuw_koppel``) en waarin de lijst ook regels typt,
    komt in ``vorm.kinderen`` zoals het nu is (bakkersproef 10 dec 2026, 3: een net aangemaakt
    subrecept met regels gaf "Ongeldige invoer"). Leeg krijgt het de rekenwijze gram: de regels
    zijn dan zijn eigen grammen (``subrecept._kind_en_schaal``)."""
    from recipes.services.calc.pas_toe.lezen import vorm_van
    from recipes.services.calc.pas_toe.opslag import NietEenduidig
    from recipes.services.calc.pas_toe.productie import lees_vorm

    # Een leeg kind dat al in de vorm zit, zonder rekenwijze: gram (anders weigert G1 elke regel).
    vorm = replace(
        vorm,
        kinderen=tuple(
            (
                replace(k, rekenwijze=Rekenwijze.GRAM)
                if not (k.regels or k.koppels or k.batch_g)
                and k.rekenwijze not in (Rekenwijze.PCT, Rekenwijze.GRAM)
                else k
            )
            for k in vorm.kinderen
        ),
    )
    al = {k.recept_id for k in vorm.kinderen}
    nodig = {
        int(g["kind"])
        for g in getypt
        if g.get("kind") and g["veld"] in KINDVELDEN and int(g["kind"]) in kindrecepten
    }
    # Een leeg subrecept komt er altijd in, ook zonder regels in de lijst: zo weet ``pas_toe``
    # dat een gewicht op zijn koppel niets weegt (bakkersproef hertest 10 dec, rood 1 en 2).
    kindrecepten = {**_lege_kinderen(vorm), **kindrecepten}
    nodig |= {pk for pk, kind in kindrecepten.items() if _is_leeg(kind)}
    nodig -= al
    erbij: list[Vorm] = []
    for kind_id in sorted(nodig):
        kind = kindrecepten[kind_id]
        if _is_leeg(kind):
            # Leeg: altijd gram (``lees_vorm`` geeft dan soms een lege rekenwijze, G1).
            erbij.append(vorm_van(kind, rekenwijze=Rekenwijze.GRAM))
            continue
        try:
            erbij.append(lees_vorm(kind))
        except NietEenduidig:
            if kind.recipe_ingredients.exists() or kind.components.exists():
                raise ValidationError(NIET_EENDUIDIG) from None
            erbij.append(vorm_van(kind, rekenwijze=Rekenwijze.GRAM))
    return replace(vorm, kinderen=(*vorm.kinderen, *erbij))


def _is_leeg(kind: Recipe) -> bool:
    return (
        not kind.batch_g and not kind.recipe_ingredients.exists() and not kind.components.exists()
    )


def _lege_kinderen(vorm: Vorm) -> dict[int, Recipe]:
    """De lege subrecepten die al aan dit recept hangen (niet het basisdeeg)."""
    from django.db.models import Exists, OuterRef, Q

    from recipes.models import RecipeComposition, RecipeIngredient

    ids = {k.kind_id for k in vorm.koppels if not som.is_rest(k)}
    if not ids:
        return {}
    leeg = (
        Recipe.objects.filter(
            Q(batch_g__isnull=True) | Q(batch_g=0), tenant_id=vorm.tenant_id, pk__in=ids
        )
        .exclude(Exists(RecipeIngredient.objects.filter(recipe=OuterRef("pk"))))
        .exclude(Exists(RecipeComposition.objects.filter(parent_recipe=OuterRef("pk"))))
    )
    return dict(leeg.in_bulk())


_SOORT = {
    "nieuwe_kindregel": "kindregel",
    "verwijder_kindregel": "kindregel",
    "nieuwe_regel": "regel",
    "verwijder_regel": "regel",
    "nieuw_koppel": "koppel",
    "verwijder_koppel": "koppel",
}


def _soort(g: dict[str, Any]) -> tuple[str, str, Any]:
    """Wat een wijziging raakt: regel of koppel (ook erbij en weg) met zijn sleutel."""
    return (_SOORT.get(g["veld"], g["veld"]), str(g["sleutel"]), g.get("kind"))


def _lijst_toegepast(
    vorm: Vorm,
    getypt: list[dict[str, Any]],
    ingredienten: dict[int, Any],
    kindrecepten: dict[int, Recipe],
    sleutels: dict[str, Sleutel] | None = None,
) -> Vorm:
    """De lijst in volgorde door ``pas_toe``. *sleutels*: de tijdelijke sleutels van een eerder
    deel van dezelfde lijst (leeg vel), aangevuld met die van dit deel; de meelcontrole geldt voor de eindstand (zoals
    ``pas_toe_reeks``, koude blik 9 dec): een wijziging die alleen weigert omdat er (nog) geen
    meel of geen batch is (``Geweigerd.wacht_tot_eind``), wacht tot het eind, met elke latere wijziging op dezelfde regel of hetzelfde koppel
    (zo blijven een tijdelijke sleutel en de volgorde per veld kloppen)."""
    nieuw: dict[str, Sleutel] = dict(sleutels or {})
    wacht: list[dict[str, Any]] = []
    for g in getypt:
        if _soort(g) in {_soort(w) for w in wacht}:
            wacht.append(g)
            continue
        poging = dict(nieuw)
        uitkomst = pas_toe(vorm, _wijziging(vorm, g, poging, ingredienten, kindrecepten))
        if isinstance(uitkomst, Geweigerd) and uitkomst.wacht_tot_eind():
            wacht.append(g)
            continue
        if isinstance(uitkomst, Geweigerd):
            raise ValidationError(uitkomst.melding)
        nieuw, vorm = poging, uitkomst
    for g in wacht:
        uitkomst = pas_toe(vorm, _wijziging(vorm, g, nieuw, ingredienten, kindrecepten))
        if isinstance(uitkomst, Geweigerd):
            raise ValidationError(uitkomst.melding)
        vorm = uitkomst
    if sleutels is not None:
        sleutels.update(nieuw)
    return vorm


def _raakt_structuur(getypt: list[dict[str, Any]], begin: Vorm, vorm: Vorm) -> bool:
    """Raakt de lijst regels of koppels? Een veld buiten de productievelden altijd; het basisdeeg
    van een variant als een eigen regel of subrecept zijn gewicht hield en dus een ander percentage
    kreeg (V-variant-basisdeeg). Zonder extra's is het de batch.

    Tot de hertest van 11 dec 2026 telden alleen de koppels: een variant met alleen losse extra's
    bewaarde dan de oude percentages (2,200 kg getypt werd 2,178 kg, rozijnen 250 g werd 272 g).
    """
    if any(g["veld"] not in PRODUCTIEVELDEN for g in getypt):
        return True
    return any(g["veld"] == "basisdeeg" for g in getypt) and (
        vorm.koppels != begin.koppels or vorm.regels != begin.regels
    )


def vorm_na_getypt(
    recept: Recipe, getypt: list[dict[str, Any]], *, in_proef: bool = False
) -> Toegepast:
    """De vorm van *recept* na de getypte wijzigingen, in volgorde (nog niet geschreven).

    *in_proef* (O3a): in een proef mag een regel van een gedeeld subrecept gewijzigd worden; bij
    proef opslaan kiest de bakker per gedeeld subrecept "alleen dit recept" of "alle recepten".
    Voor het rekenen telt dit recept dan als zijn enige ouder.

    Raises:
        ValidationError: een sleutel die niet bij dit recept hoort, een ingrediënt van een andere
            bakkerij, een deeg dat niet eenduidig is (tot R7c), of de melding van een tak.
    """
    from recipes.services.calc.pas_toe.stuk import stuk_volgt
    from recipes.services.recept_leeg_vel import als_eindstand, is_leeg

    begin = _begin(recept, met_kinderen=bool(kinderen_van(getypt)), ook_gedeeld=in_proef)
    if in_proef:
        begin = replace(begin, koppels=tuple(replace(k, ouders=1) for k in begin.koppels))
    ids = {g["ingredient"] for g in getypt if g.get("ingredient")}
    ingredienten = (
        Ingredient.objects.filter(tenant_id=recept.tenant_id, pk__in=ids).in_bulk() if ids else {}
    )
    kindrecepten = _nieuwe_kinderen(recept, getypt)
    begin = _met_nieuwe_kinderen(begin, getypt, kindrecepten)
    vorm, geleend = _geleende_batch(begin)
    if is_leeg(begin):
        # Regel "leeg vel" (besluit 1a): de lijst als eindstand, verder de gewone weg.
        vorm = als_eindstand(
            vorm,
            getypt,
            ingredienten,
            lambda v, lijst, sleutels: _lijst_toegepast(
                v, lijst, ingredienten, kindrecepten, sleutels
            ),
        )
    else:
        vorm = _lijst_toegepast(vorm, getypt, ingredienten, kindrecepten)
    # Alleen een gewijzigd subrecept gaat mee naar de schrijver: een ongewijzigd kind met een
    # aangevulde batch (``lees_vorm``) zou anders een bestaand recept veranderen.
    kinderen = (replace(k, batch_g=None) if k.recept_id in geleend else k for k in vorm.kinderen)
    vorm = replace(vorm, kinderen=tuple(k for k in kinderen if k not in begin.kinderen))
    productie = any(g["veld"] in PRODUCTIEVELDEN for g in getypt)
    if productie and vorm.per_batch:
        vorm = stuk_volgt(vorm)  # zoals ``productie_vorm`` (V-batch)
    structuur = _raakt_structuur(getypt, begin, vorm)
    alleen_recept = not structuur and (
        som.is_procent(begin) or (vorm.regels, vorm.koppels) == (begin.regels, begin.koppels)
    )
    if alleen_recept:
        vorm = replace(vorm, regels=begin.regels, koppels=begin.koppels, kinderen=begin.kinderen)
    return Toegepast(begin, vorm, alleen_recept, productie)


def voorbeeld_getypt(
    recept: Recipe,
    tenant: Tenant,
    getypt: list[dict[str, Any]],
    producten: list[dict[str, Any]] | None = None,
    *,
    in_proef: bool = False,
) -> dict[str, Any]:
    """Het rekenblad zoals het na ``sla_getypt_op`` met *getypt* zou zijn; schrijft niets.

    *in_proef*: een nieuwe proef die nog niet is opgeslagen; een regel van een gedeeld subrecept
    mag dan, zoals ``vorm_na_getypt`` in een proef (koude blik 7f7b4953d, M5).

    *producten* (R9d): de getypte stuks en gewichten van een nieuwe proef die nog niet is
    opgeslagen, zoals proef opslaan ze daarna bewaart (``zet_producten_in_proef``); dan de echte
    opslag, teruggedraaid, met per product ``in_gebruik`` (zoals ``rekenblad_voorbeeld.voorbeeld``).

    Raises:
        ValidationError: zoals ``vorm_na_getypt``, en wat de voorraadcontrole weigert.
    """
    from recipes.services.calc.stand import Stand, recept_in_stand
    from recipes.services.productgewicht import afleidstand
    from recipes.services.rekenblad import rekenblad
    from recipes.services.voorbeeld_geheugen import (
        _producten,
        _tabellen_zijn_de_vorm,
        _volg,
        getallen_van,
        hele_batches_droog,
    )

    werk = Recipe.objects.select_related("tenant").get(pk=recept.pk, tenant=tenant)
    if producten:
        from recipes.services.rekenblad_voorbeeld import met_in_gebruik

        return met_in_gebruik(
            _teruggedraaid(werk, tenant, getypt, producten, in_proef=in_proef), None, werk
        )
    if not getypt:
        return rekenblad(werk)
    toegepast = vorm_na_getypt(werk, getypt, in_proef=in_proef)
    if toegepast.alleen_recept and not _tabellen_zijn_de_vorm(werk, toegepast.begin):
        # Een oude gram naast een percentage blijft bij opslaan staan en de motor rekent er per
        # batch anders mee dan de vorm: dan de echte opslag, teruggedraaid.
        return _teruggedraaid(werk, tenant, getypt, in_proef=in_proef)
    if toegepast.productie:
        copy.copy(werk).clean()  # het vangnet van de productieopslag (verbruik + stuks)
    # Een gewijzigd subrecept (kindregel) rekent mee in zijn eigen stand.
    standen = {k.recept_id: Stand(k) for k in toegepast.vorm.kinderen}
    standen[werk.pk] = Stand(toegepast.vorm)
    na = recept_in_stand(werk, standen)
    producten = _producten(werk)
    if toegepast.vorm.per_batch and not werk.batch_invoer:
        hele_batches_droog(na, producten)
    if toegepast.productie or werk.batch_invoer:
        _volg(na, producten, afleidstand(werk))
    return rekenblad(werk, standen, getallen_van(producten))


def _teruggedraaid(
    werk: Recipe,
    tenant: Tenant,
    getypt: list[dict[str, Any]],
    producten: list[dict[str, Any]] | None = None,
    *,
    in_proef: bool = False,
) -> dict[str, Any]:
    from recipes.services.productgewicht import zet_producten_in_proef
    from recipes.services.rekenblad import rekenblad
    from recipes.services.rekenblad_voorbeeld import _Terugdraaien

    try:
        with geen_audit(), transaction.atomic():
            sla_getypt_op(
                werk, tenant, getypt, loaded_updated_at=werk.updated_at, in_proef=in_proef
            )
            if producten:
                zet_producten_in_proef(
                    Recipe.objects.select_related("tenant").get(pk=werk.pk, tenant=tenant),
                    producten,
                )
            raise _Terugdraaien(
                rekenblad(Recipe.objects.select_related("tenant").get(pk=werk.pk, tenant=tenant))
            )
    except _Terugdraaien as klaar:
        return klaar.uitkomst


def sla_getypt_op(
    recept: Recipe,
    tenant: Tenant,
    getypt: list[dict[str, Any]],
    *,
    loaded_updated_at: datetime | None,
    kop: dict[str, Any] | None = None,
    in_proef: bool = False,
    actor: Any = None,
    request: Any = None,
) -> Recipe:
    """Bewaar de getypte wijzigingen in één transactie; geeft het verse recept. Een lege lijst
    zonder kop schrijft niets en logt niets (G8). *kop* (O1, ``recept_kop``): naam, categorie,
    bereiding, voorraad en uitgang, in dezelfde transactie.

    Raises:
        Verouderd: het recept is na *loaded_updated_at* gewijzigd.
        ValidationError: geen stale-write-guard, een andere bakkerij, of zoals ``vorm_na_getypt``;
            niets is bewaard.
    """
    from recipes.services.calc.schrijf import schrijf_vorm
    from recipes.services.productgewicht import afleidstand, zet_productgewichten
    from recipes.services.recept_kop import zet_kop
    from recipes.services.recept_opslaan import Verouderd

    if loaded_updated_at is None:
        raise ValidationError("Stale-write-guard: loaded_updated_at ontbreekt (fail-closed)")
    if recept.tenant_id != tenant.pk:
        raise ValidationError("Recept hoort niet bij deze bakkerij.")
    with transaction.atomic():
        recept = Recipe.objects.select_for_update().get(pk=recept.pk, tenant=tenant)
        if loaded_updated_at < recept.updated_at:
            raise Verouderd(_("Recept is intussen gewijzigd - herlaad de pagina"))
        kop_gewijzigd = zet_kop(recept, tenant, kop) if kop else False
        if not getypt:
            if kop_gewijzigd:
                recept.refresh_from_db()
                _log_opslag(recept, tenant, ["kop"], actor, request)
            return recept
        volgen = recept.batch_invoer or any(g["veld"] in PRODUCTIEVELDEN for g in getypt)
        vorig = afleidstand(recept) if volgen else None
        toegepast = vorm_na_getypt(recept, getypt, in_proef=in_proef)
        if toegepast.productie:
            recept.clean()
        schrijf_vorm(recept, toegepast.vorm, alleen_recept=toegepast.alleen_recept)
        if vorig is not None:
            zet_productgewichten(recept, vorig=vorig, actor=actor, request=request)
        recept.refresh_from_db()
        _log_opslag(
            recept,
            tenant,
            [g["veld"] for g in getypt] + (["kop"] if kop_gewijzigd else []),
            actor,
            request,
        )
    return recept


def _log_opslag(
    recept: Recipe, tenant: Tenant, velden: list[str], actor: Any, request: Any
) -> None:
    log_activity(
        tenant=tenant,
        actor=actor,
        action="recipe_saved",
        target_type="recipe",
        target_id=recept.pk,
        target_label=recept.name,
        changes={"wijzigingen": velden},
        request=request,
    )

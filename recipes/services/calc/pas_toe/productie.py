"""Productievelden en kindregels via ``pas_toe`` (COMMIT_R6f, ADR-0028).

``productie_vorm``: aantal, verlies, batch en per batch worden ``ZetAantal``/
``ZetVerlies``/``ZetBatch``/``ZetPerBatch`` (``invoer.wijzigingen_uit_productie``); de aanroeper schrijft de
vorm met ``schrijf_vorm``. ``sla_kindregels_op``: een regel van een subrecept met één ouder,
gewijzigd in de ouder, wordt ``ZetKindregel`` (V-kindregel): de gram komt terug en het koppel
volgt. Geen eigen omrekening gram -> %: dat doet de tak.

# audit: geen gebruikersactie - onderdeel van update_recipe_production en
# update_recipe_structure, die zelf loggen
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.core.exceptions import ValidationError

from recipes.constants import Rekenwijze
from recipes.services.calc.pas_toe import pas_toe, pas_toe_reeks, som
from recipes.services.calc.pas_toe.invoer import (
    ProductieIn,
    RegelIn,
    wijzigingen_uit_kindregels,
    wijzigingen_uit_productie,
)
from recipes.services.calc.pas_toe.lezen import batch_uit_motor, vorm_van
from recipes.services.calc.pas_toe.opslag import NietEenduidig, standaardbatch
from recipes.services.calc.pas_toe.stuk import stuk_volgt
from recipes.services.calc.pas_toe.subrecept import GEDEELD
from recipes.services.calc.pas_toe.vorm import Geweigerd, Vorm, Wijziging, ZetKindregel, ZetRegel
from recipes.services.calc.rekenwijze import afgeleide_rekenwijze
from recipes.services.calc.schrijf import schrijf_vorm, zelfde_getal

if TYPE_CHECKING:
    from core.models import Tenant
    from recipes.models import Recipe


def _gramsom(vorm: Vorm) -> Decimal | None:
    """Een gramdeeg zonder batch: de som van zijn gewichten (leeg als er een koppel zonder
    gewicht in zit of er niets weegt)."""
    if som.is_procent(vorm) or any(k.rekenwijze != Rekenwijze.GRAM for k in vorm.koppels):
        return None
    totaal = sum((r.getal or som.NUL for r in vorm.regels), som.NUL)
    totaal += sum((k.getal or som.NUL for k in vorm.koppels), som.NUL)
    return som.gram(totaal) if totaal > 0 else None


def _met_batch(vorm: Vorm, recept: Recipe) -> Vorm:
    if vorm.batch_g is not None:
        return vorm
    batch = batch_uit_motor(recept) or _gramsom(vorm) or standaardbatch(vorm)
    return replace(vorm, batch_g=batch)


def lees_vorm(recept: Recipe, *, met_kinderen: bool = False, ook_gedeeld: bool = False) -> Vorm:
    """De vorm om op te rekenen: een lege rekenwijze afgeleid (zoals de structuuropslag), een
    lege batch gevuld met wat het scherm toont; met ``met_kinderen`` ook de kinderen zo.

    Raises:
        NietEenduidig: het deeg heeft geen eenduidige rekenwijze (de oude weg, tot R7c).
    """
    from recipes.models import Recipe as RecipeModel

    vorm = vorm_van(recept, met_kinderen=met_kinderen, ook_gedeeld=ook_gedeeld)
    if vorm.basisdeeg is None and vorm.rekenwijze not in (Rekenwijze.PCT, Rekenwijze.GRAM):
        uitkomst = afgeleide_rekenwijze(recept)
        if not uitkomst.eenduidig or uitkomst.recept not in (Rekenwijze.PCT, Rekenwijze.GRAM):
            raise NietEenduidig
        vorm = replace(vorm_van(recept, rekenwijze=uitkomst.recept), kinderen=vorm.kinderen)
    if vorm.kinderen:
        recepten = RecipeModel.objects.filter(
            pk__in=[k.recept_id for k in vorm.kinderen], tenant_id=recept.tenant_id
        ).in_bulk()
        vorm = replace(
            vorm,
            kinderen=tuple(
                _kind_vorm(k, recepten[k.recept_id])
                for k in vorm.kinderen
                if k.recept_id in recepten
            ),
        )
    return _met_batch(vorm, recept)


def _kind_vorm(kind: Vorm, recept: Recipe) -> Vorm:
    try:
        return (
            lees_vorm(recept)
            if kind.rekenwijze not in (Rekenwijze.PCT, Rekenwijze.GRAM)
            else (_met_batch(kind, recept))
        )
    except NietEenduidig:
        return kind


def _toegepast(vorm: Vorm, wijzigingen: list[Wijziging]) -> Vorm:
    """De reeks op *vorm*; de meelcontrole geldt voor de eindstand (``pas_toe_reeks``)."""
    uitkomst = pas_toe_reeks(vorm, wijzigingen)
    if isinstance(uitkomst, Geweigerd):
        raise ValidationError(uitkomst.melding)
    return uitkomst


def productie_vorm(
    recept: Recipe,
    productie: ProductieIn,
    vorm: Vorm | None = None,
) -> tuple[Vorm, bool]:
    """De vorm na de productie-invoer (nog niet geschreven), en of een tak de regels of koppels
    veranderde (een gramdeeg schaalt mee met een nieuw stuk of aantal); in een deeg met meel
    raakt een productiewijziging alleen batch, stuk, aantal en verlies.

    Raises:
        NietEenduidig: het deeg is niet eenduidig (de aanroeper neemt de oude weg).
        ValidationError: een tak weigert (stuk 0, per batch op een variant, ...).

    *vorm*: de vorm om van uit te gaan, als die nog niet in de tabellen staat (het voorbeeld na
    een structuurwijziging in het geheugen, R14d); leeg = ``lees_vorm(recept)``.
    """
    vorm = vorm if vorm is not None else lees_vorm(recept)
    uit = _toegepast(vorm, wijzigingen_uit_productie(vorm, productie))
    if uit.per_batch:
        # V-batch: per batch volgt het stuk altijd uit de batch, ook als er niets wijzigde (een
        # verlies dat vóór deze opslag al gezet werd, zoals bij het herstel van een snapshot).
        uit = stuk_volgt(uit)
    if som.is_procent(vorm):
        return uit, False
    return uit, (uit.regels, uit.koppels) != (vorm.regels, vorm.koppels)


def _getal(waarde: Any) -> Decimal | None:
    return None if waarde in (None, "") else Decimal(str(waarde))


def kindregels_in(
    kind: Recipe, tenant: Tenant, ingredienten: list[dict[str, Any]]
) -> list[RegelIn]:
    """De regels van een subrecept zoals het scherm ze stuurt, op ingrediënt-id. De invoerstand
    per regel blijft wat hij was (het scherm stuurt hem niet mee); een gram gelijk aan de
    opgeslagen gram is niet getypt."""
    from recipes.models import Ingredient, RecipeIngredient
    from recipes.services.ingredient_crud import get_or_create_ingredient

    opgeslagen: dict[int, list[tuple[str, Decimal | None]]] = {}
    for ing_id, modus, gram in kind.recipe_ingredients.order_by("display_order", "pk").values_list(
        "ingredient_id", "input_mode", "amount_grams"
    ):
        opgeslagen.setdefault(ing_id, []).append((modus, gram))
    uit: list[RegelIn] = []
    for regel in ingredienten:
        naam = (regel.get("ingredient_name") or "").strip()
        if not regel.get("ingredient_id") and not naam:
            continue
        if regel.get("ingredient_id"):
            ingredient = Ingredient.objects.get(pk=regel["ingredient_id"], tenant=tenant)
        else:
            ingredient, _ = get_or_create_ingredient(tenant, naam)
        modus, oud_gram = (opgeslagen.get(ingredient.pk) or [(kind.input_mode, None)]).pop(0)
        gram = _getal(regel.get("amount_grams"))
        if regel.get("input_mode") in ("gram", "pct"):
            modus = regel["input_mode"]
        elif oud_gram is not None and zelfde_getal(
            RecipeIngredient, "amount_grams", oud_gram, gram
        ):
            modus = "pct"
        uit.append(
            RegelIn(
                ingredient.pk,
                _getal(regel.get("percentage")),
                gram,
                bool(regel.get("is_flour")),
                bool(regel.get("is_weekwater")),
                modus,
            )
        )
    return uit


def sla_kindregel_op(
    recipe: Recipe,
    kind: Recipe,
    tenant: Tenant,
    ingredienten: list[dict[str, Any]],
    *,
    gedeeld_toegestaan: bool = False,
) -> bool:
    """Bewaar de regels van subrecept *kind* zoals het scherm ze in *recipe* stuurt; geeft of er
    iets veranderde (G8: ongewijzigd = niets geschreven).

    Een gedeeld subrecept (meer ouders) wordt alleen in een proef gewijzigd
    (*gedeeld_toegestaan*, teruggedraaide transactie, B8b): dan op het subrecept zelf.

    Raises:
        ValidationError: gedeeld buiten een proef, of een tak weigert; niets bewaard.
    """
    regels_in = kindregels_in(kind, tenant, ingredienten)
    try:
        kind_vorm = lees_vorm(kind)
    except NietEenduidig:
        kind_vorm = _met_batch(vorm_van(kind, rekenwijze=_rekenwijze_uit(regels_in)), kind)
    wijzigingen = wijzigingen_uit_kindregels(kind_vorm, regels_in)
    if isinstance(wijzigingen, Geweigerd):
        raise ValidationError(wijzigingen.melding)
    if not wijzigingen:
        return False
    from recipes.models import RecipeComposition

    ouders = (
        RecipeComposition.objects.filter(child_recipe=kind)
        .values("parent_recipe_id")
        .distinct()
        .count()
    )
    if ouders > 1 and not gedeeld_toegestaan:
        raise ValidationError(GEDEELD)
    ouder = _ouder_met_kind(recipe, kind_vorm) if ouders == 1 else None
    if ouder is None:
        # Gedeeld in een proef, een basisdeeg, of een ouder die niet eenduidig is: op het
        # subrecept zelf; het koppel in de ouder blijft (zoals voorheen).
        schrijf_vorm(kind, _toegepast(kind_vorm, wijzigingen))
        return True
    # V-kindregel: het koppel groeit met het kind mee (in gram, het meel van de ouder blijft),
    # zoals het scherm het toont (``syncCompositionFromChild``). Oude grammen in de ouder blijven.
    schrijf_vorm(recipe, _in_ouder(ouder, kind.pk, wijzigingen), behoud_oude_grammen=True)
    return True


def _ouder_met_kind(recipe: Recipe, kind: Vorm) -> Vorm | None:
    """De vorm van de ouder met *kind* (zoals ``sla_kindregel_op`` het las) als zijn kind; leeg
    als de ouder niet eenduidig is of het kind er niet als gewoon subrecept in zit (basisdeeg)."""
    try:
        ouder = lees_vorm(recipe)
    except NietEenduidig:
        return None
    koppel = next((k for k in ouder.koppels if k.kind_id == kind.recept_id), None)
    if koppel is None or som.is_rest(koppel):
        return None
    if not kind.batch_g:
        # Een subrecept dat zelf nooit gewogen is (alleen procenten): in zijn enige ouder weegt
        # het wat het koppel weegt.
        gewicht = som.koppel_grammen(ouder).get(koppel.sleutel)
        kind = replace(kind, batch_g=som.batch(gewicht, ouder) if gewicht and gewicht > 0 else None)
    return replace(ouder, kinderen=(kind,))


def _kind_van(ouder: Vorm, kind_id: int) -> Vorm:
    return next(k for k in ouder.kinderen if k.recept_id == kind_id)


def _met_kind(ouder: Vorm, kind: Vorm) -> Vorm:
    return replace(
        ouder,
        kinderen=tuple(kind if k.recept_id == kind.recept_id else k for k in ouder.kinderen),
    )


def _kindregel(ouder: Vorm, kind_id: int, wijziging: ZetRegel) -> Vorm:
    """Een getypte regel via ``ZetKindregel``: het koppel volgt, de gram komt terug."""
    kind = _kind_van(ouder, kind_id)
    waarde = wijziging.waarde
    if wijziging.eenheid == "gram":
        # De regels van het kind komen op zijn eigen schaal; ZetKindregel wil de gram zoals
        # hij in deze ouder weegt.
        koppel = next(k for k in ouder.koppels if k.kind_id == kind_id)
        gewicht = som.koppel_grammen(ouder)[koppel.sleutel]
        if not kind.batch_g or kind.batch_g <= 0 or gewicht <= 0:
            raise ValidationError("Dit subrecept heeft nog geen gewicht in dit recept.")
        waarde = waarde * gewicht / kind.batch_g
    uitkomst = pas_toe(ouder, ZetKindregel(kind_id, wijziging.sleutel, wijziging.eenheid, waarde))
    if isinstance(uitkomst, Geweigerd):
        raise ValidationError(uitkomst.melding)
    return uitkomst


def _in_ouder(ouder: Vorm, kind_id: int, wijzigingen: list[Wijziging]) -> Vorm:
    """Een getypte regel via ``ZetKindregel`` (het koppel volgt, de gram komt terug); een regel
    erbij of weg op het kind zelf (het koppel blijft, zoals voorheen). Zo'n regel die alleen
    weigert omdat het kind (nog) geen meel heeft, wacht tot het eind (``pas_toe_reeks``)."""
    wacht: list[Wijziging] = []
    for wijziging in wijzigingen:
        if isinstance(wijziging, ZetRegel):
            ouder = _kindregel(ouder, kind_id, wijziging)
            continue
        uitkomst = pas_toe(_kind_van(ouder, kind_id), wijziging)
        if isinstance(uitkomst, Geweigerd) and uitkomst.wacht_op_meel():
            wacht.append(wijziging)
            continue
        if isinstance(uitkomst, Geweigerd):
            raise ValidationError(uitkomst.melding)
        ouder = _met_kind(ouder, uitkomst)
    if wacht:
        ouder = _met_kind(ouder, _toegepast(_kind_van(ouder, kind_id), wacht))
    return ouder


def _rekenwijze_uit(regels_in: list[RegelIn]) -> str:
    """Een subrecept zonder rekenwijze (nog leeg): meel met een getal = procentdeeg, nergens een
    percentage = gramdeeg (zoals de structuuropslag)."""
    if any(r.is_flour and (r.percentage or r.amount_grams) for r in regels_in):
        return Rekenwijze.PCT
    if any(r.percentage is not None for r in regels_in):
        raise ValidationError("Dit subrecept is niet eenduidig; open het subrecept zelf.")
    return Rekenwijze.GRAM

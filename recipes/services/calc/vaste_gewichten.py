"""Een vast gewicht in een procentdeeg omrekenen naar wat productie er nu van afweegt (ADR-0027).

Een regel of koppeling die alleen een gewicht draagt in een deeg dat in procenten rekent (een
voordeeg van 90 g in een procentbrood, een vulling van 300 g in een variant op een basisdeeg),
maakt het deeg niet eenduidig: productie weegt zo'n gewicht los, bovenop het doelgewicht. Bij
opslaan wordt het een percentage van het meel dat productie nu afweegt (besluit productowner 5 dec
2026, 1a: het totaal blijft wat het recept zegt). Daarna rekent de server het recept.

Vroeger ging dat tegen het meelgewicht dat in de database stond, en dat is vaak verouderd: het
herstelcommando maakte zo van 90 g voordeeg 983 g, en een variant met een vulling van 300 g
kreeg 147 g.

- Variant op een basisdeeg: het percentage geldt tegen het meel van het basisdeeg. Het
  basisdeeg is de rest, dus elke gram blijft bij de huidige batch gelijk.
- Procentdeeg met eigen meel: het percentage geldt tegen dat meel. Het vaste gewicht valt
  daarna binnen het doelgewicht; de rest van het deeg wordt zoveel lichter.
- Een koppeling zonder gewicht en zonder percentage krijgt wat productie er nu van afweegt (het
  hele subrecept): in een procentdeeg alleen als percentage, in een gramdeeg als gewicht.
- Een gramdeeg (geen percentages, geen basisdeeg) blijft zoals hij is; alleen een koppeling
  zonder hoeveelheid krijgt het gewicht dat productie er nu van afweegt.
- Geen meel om tegen te rekenen (een procentdeeg zonder eigen meel, zoals een Liberté met
  percentages): niets omrekenen; het recept blijft niet eenduidig.

Alleen wat de bakker niet aanraakte, gaat tegen de stand van productie. Een getypt gewicht gaat
zoals altijd tegen het meel dat het scherm meestuurt; heeft het deeg geen eigen meel (een
variant), dan ook tegen het meel van het basisdeeg.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING

from recipes.models import RecipeComposition, RecipeIngredient

if TYPE_CHECKING:
    from recipes.models import Recipe
    from recipes.services.recipe_calc import CalculationResult, ComponentResult
    from recipes.services.recipe_create import ComponentInput, IngredientInput

_D0 = Decimal("0")
_D100 = Decimal("100")
_Q4 = Decimal("0.0001")
_Q2 = Decimal("0.01")


@dataclass(frozen=True)
class Productiestand:
    """Wat productie nu afweegt van één deeg, op zijn eigen batch."""

    # Het meel waartegen een percentage geldt: het eigen meel, of bij een variant dat van het
    # basisdeeg. None: geen meel om tegen te rekenen.
    basis: Decimal | None
    # regel-id -> gram (alleen regels die productie afweegt)
    regels: dict[int, Decimal]
    # subrecept-id -> gram van de hele tak (koppelingen naast het basisdeeg)
    koppels: dict[int, Decimal]


def _is_rest(role: str, percentage: Decimal | None, amount_grams: Decimal | None) -> bool:
    return role == "basisdeeg" and percentage is None and amount_grams is None


def _takken(result: CalculationResult, recipe_id: int) -> dict[int, list[ComponentResult]]:
    """Per direct subrecept de onderdelen van zijn tak (de motor levert ze diepte-eerst)."""
    takken: dict[int, list[ComponentResult]] = {}
    huidig: list[ComponentResult] | None = None
    for comp in result.components:
        if comp.depth == 0:
            huidig = None
            continue
        if comp.depth == 1 and comp.parent_recipe_id == recipe_id:
            huidig = takken.setdefault(comp.recipe_id, [])
        if huidig is not None:
            huidig.append(comp)
    return takken


def _meel(comp: ComponentResult) -> Decimal:
    return sum((i.grams for i in comp.ingredients if i.is_flour), _D0)


def productiestand(recipe: Recipe) -> Productiestand | None:
    """Wat productie nu afweegt van *recipe*; None als het recept niet door te rekenen is."""
    from recipes.services.calc.batch_vullen import opgeslagen_uitkomst

    try:
        result = opgeslagen_uitkomst(recipe)
    except (ValueError, ArithmeticError):
        return None
    wortel = next((c for c in result.components if c.depth == 0), None)
    if wortel is None:
        return None
    takken = _takken(result, recipe.pk)
    koppels = {
        kind: sum((i.grams for c in tak for i in c.ingredients), _D0)
        for kind, tak in takken.items()
    }
    koppelingen = list(RecipeComposition.objects.filter(parent_recipe=recipe))
    rest = [k for k in koppelingen if _is_rest(k.role, k.percentage, k.amount_grams)]
    if rest:
        return _variantstand(recipe, result.total_dough_weight, rest[0], koppelingen, koppels)
    basis = _meel(wortel)
    return Productiestand(
        basis=basis if basis > _D0 else None,
        regels={i.regel_id: i.grams for i in wortel.ingredients if i.regel_id is not None},
        koppels=koppels,
    )


def _deeg_per_meel(basisdeeg: Recipe) -> Decimal | None:
    """Gewicht van het basisdeeg per gram van zijn eigen meel (schaalvrij), of None."""
    from recipes.services.calc.batch_vullen import opgeslagen_uitkomst

    try:
        result = opgeslagen_uitkomst(basisdeeg)
    except (ValueError, ArithmeticError):
        return None
    wortel = next((c for c in result.components if c.depth == 0), None)
    meel = _meel(wortel) if wortel is not None else _D0
    totaal = sum((i.grams for c in result.components for i in c.ingredients), _D0)
    return totaal / meel if meel > _D0 else None


def _variantstand(
    recipe: Recipe,
    doel: Decimal,
    rest: RecipeComposition,
    koppelingen: list[RecipeComposition],
    koppels: dict[int, Decimal],
) -> Productiestand:
    """Een variant op een basisdeeg: het meel waartegen de eigen regels gelden.

    Na omrekenen rekent de motor de variant met geleend meel: elke eigen regel en koppeling een
    percentage van het meel van het basisdeeg, het basisdeeg de rest. Dat meel is dan
    (doel - vaste gewichten) / (som van de percentages + deeg per meel van het basisdeeg), zodat
    elk vast gewicht bij de huidige batch gelijk blijft. Niet uit de productie van nu gelezen:
    met een procentregel naast een gramregel rekent de motor een variant nu fout (het hele deeg
    ging naar de procentregel en het basisdeeg werd 0 g, harnas 34).
    """
    regels = list(RecipeIngredient.objects.filter(recipe=recipe))
    eigen_koppels = [k for k in koppelingen if k.pk != rest.pk]
    vast = sum(
        (r.amount_grams for r in regels if r.percentage is None and r.amount_grams is not None),
        _D0,
    )
    vast += sum(
        (koppels.get(k.child_recipe_id, _D0) for k in eigen_koppels if k.percentage is None),
        _D0,
    )
    pct = sum((r.percentage or _D0 for r in regels), _D0)
    pct += sum((k.percentage or _D0 for k in eigen_koppels), _D0)
    verhouding = _deeg_per_meel(rest.child_recipe)
    basis: Decimal | None = None
    if verhouding is not None and doel - vast > _D0:
        basis = (doel - vast) / (pct / _D100 + verhouding)
    return Productiestand(
        basis=basis if basis and basis > _D0 else None,
        regels={
            r.pk: r.amount_grams
            for r in regels
            if r.percentage is None and r.amount_grams is not None
        },
        koppels=koppels,
    )


def _pct(gram: Decimal, basis: Decimal) -> Decimal:
    return (gram / basis * _D100).quantize(_Q4, rounding=ROUND_HALF_UP)


def _onaangeraakte_regels(
    recipe: Recipe, regels: list[IngredientInput]
) -> dict[int, RecipeIngredient]:
    """Invoerpositie -> de opgeslagen regel met alleen een gewicht, als de invoer dat gewicht
    onveranderd terugstuurt (zelfde ingrediënt, op volgorde van voorkomen)."""
    from recipes.services.calc.schrijf import zelfde_getal

    vrij: dict[str, list[RecipeIngredient]] = {}
    for opgeslagen in (
        RecipeIngredient.objects.filter(recipe=recipe)
        .select_related("ingredient")
        .order_by("display_order", "pk")
    ):
        vrij.setdefault(opgeslagen.ingredient.name.casefold(), []).append(opgeslagen)
    uit: dict[int, RecipeIngredient] = {}
    for pos, invoer in enumerate(regels):
        kandidaten = vrij.get(invoer.ingredient_name.strip().casefold())
        gevonden = kandidaten.pop(0) if kandidaten else None
        if gevonden is None:
            continue
        rij = gevonden
        if (
            rij.percentage is None
            and rij.amount_grams is not None
            and invoer.percentage is None
            and zelfde_getal(
                RecipeIngredient, "amount_grams", rij.amount_grams, invoer.amount_grams
            )
        ):
            uit[pos] = rij
    return uit


def _onaangeraakte_koppels(
    recipe: Recipe, koppels: list[ComponentInput]
) -> dict[int, RecipeComposition]:
    """Subrecept-id -> de opgeslagen koppeling zonder percentage, als de invoer haar hoeveelheid
    onveranderd terugstuurt (alleen een gewicht, of helemaal niets)."""
    from recipes.services.calc.schrijf import zelfde_getal

    opgeslagen = {
        k.child_recipe_id: k
        for k in RecipeComposition.objects.filter(parent_recipe=recipe, percentage__isnull=True)
    }
    uit: dict[int, RecipeComposition] = {}
    for invoer in koppels:
        k = opgeslagen.get(invoer.child_recipe_id or 0)
        if (
            k is not None
            and invoer.percentage is None
            and not _is_rest(k.role, k.percentage, k.amount_grams)
            and zelfde_getal(RecipeComposition, "amount_grams", k.amount_grams, invoer.amount_grams)
        ):
            uit[k.child_recipe_id] = k
    return uit


def _rekent_in_procenten(regels: list[IngredientInput], koppels: list[ComponentInput]) -> bool:
    """Wordt dit deeg een procentdeeg of een variant op een basisdeeg (zoals `bepaal` kiest)?"""
    if any(_is_rest(k.role, k.percentage, k.amount_grams) for k in koppels):
        return True
    return any((r.percentage or _D0) > _D0 for r in regels) or any(
        (k.percentage or _D0) > _D0 for k in koppels
    )


def _vul_lege_koppels_in_gramdeeg(recipe: Recipe, koppels: list[ComponentInput]) -> None:
    """Een gramdeeg met een onaangeraakte koppeling zonder hoeveelheid: die krijgt het gewicht
    dat productie er nu van afweegt (het hele subrecept). Daarna schaalt hij mee in plaats van
    los bovenop het doelgewicht te komen (besluit 1a)."""
    leeg = [
        k
        for k in koppels
        if k.percentage is None and k.amount_grams is None and k.role != "basisdeeg"
    ]
    if not leeg or not recipe.pk:
        return
    stil = _onaangeraakte_koppels(recipe, leeg)
    stand = productiestand(recipe) if stil else None
    if stand is None:
        return
    for koppel in leeg:
        kind = koppel.child_recipe_id or 0
        if kind in stil and stand.koppels.get(kind, _D0) > _D0:
            koppel.amount_grams = stand.koppels[kind].quantize(_Q2, rounding=ROUND_HALF_UP)


def _vul_regels(
    recipe: Recipe, regels: list[IngredientInput], stand: Productiestand, geleend: bool
) -> None:
    """Regels met alleen een gewicht: onaangeraakt tegen productie, getypt alleen bij geleend meel."""
    assert stand.basis is not None
    onaangeraakt = _onaangeraakte_regels(recipe, regels)
    for pos, regel in enumerate(regels):
        if regel.percentage is not None or regel.amount_grams is None:
            continue
        rij = onaangeraakt.get(pos)
        if rij is not None:
            regel.percentage = _pct(stand.regels.get(rij.pk, regel.amount_grams), stand.basis)
        elif geleend:
            regel.percentage = _pct(regel.amount_grams, stand.basis)


def _vul_koppels(
    recipe: Recipe, koppels: list[ComponentInput], stand: Productiestand, geleend: bool
) -> None:
    """Koppelingen zonder percentage (naast het basisdeeg): zelfde regel als bij de regels."""
    assert stand.basis is not None
    stil = _onaangeraakte_koppels(recipe, koppels)
    for koppel in koppels:
        if koppel.percentage is not None or koppel.role == "basisdeeg":
            continue
        kind = koppel.child_recipe_id or 0
        if kind in stil and kind in stand.koppels:
            gram = stand.koppels[kind]
        elif koppel.amount_grams is not None and geleend:
            gram = koppel.amount_grams
        else:
            continue
        # Een koppeling die leeg was, wordt een gewone procentkoppeling (alleen een percentage):
        # met een gewicht erbij stuurde het scherm bij de volgende opslag alleen het percentage
        # terug en wiste het het gewicht (harnas 13).
        if koppel.amount_grams is not None:
            koppel.amount_grams = gram.quantize(_Q2, rounding=ROUND_HALF_UP)
        koppel.percentage = _pct(gram, stand.basis)


def _iets_om_te_rekenen(regels: list[IngredientInput], koppels: list[ComponentInput]) -> bool:
    return any(r.percentage is None and r.amount_grams is not None for r in regels) or any(
        k.percentage is None and k.role != "basisdeeg" for k in koppels
    )


def vul_vaste_gewichten(
    recipe: Recipe,
    regels: list[IngredientInput],
    koppels: list[ComponentInput],
    invoer_meel: Decimal | None,
) -> None:
    """Reken vaste gewichten in de invoer om, vóór de opslag ze schrijft (in-place).

    Zie het module-docstring. *invoer_meel*: het meel dat de invoer meestuurt (zelfde bron als
    de gewone afleiding); getypte gewichten blijven daarbij, behalve als het deeg geen eigen
    meel heeft.
    """
    if not _rekent_in_procenten(regels, koppels):
        _vul_lege_koppels_in_gramdeeg(recipe, koppels)
        return
    if not recipe.pk or not _iets_om_te_rekenen(regels, koppels):
        return
    stand = productiestand(recipe)
    if stand is None or stand.basis is None:
        return
    geleend = not (invoer_meel and invoer_meel > _D0)
    _vul_regels(recipe, regels, stand, geleend)
    _vul_koppels(recipe, koppels, stand, geleend)

"""Het stuksgewicht van een variant: het basisdeeg plus de eigen extra's.

Besluit productowner (7 dec 2026, "1a", mockup variant-gewicht kolom A): een variant met een extra
ingrediënt houdt het basisdeeg gelijk en de extra komt erbij. Broodje aap weegt 920 g af; met
100 g noten weegt de variant 1.020 g af. De rekenmotor rekent een variant met het basisdeeg als
rest (``RecipeComposition.percentage`` en ``amount_grams`` leeg): het basisdeeg is het doel min
de extra's. Groeide het stuksgewicht niet mee met een extra, dan sneed die extra in het deeg.
Deze service houdt bij het opslaan het deeg gelijk aan wat het was en laat het stuk meegroeien
(of krimpen als een extra weggaat); de motor zelf blijft ongewijzigd. Een variant met een eigen
stukgewicht (zelfde deeg, kleiner broodje) blijft zo ook gewoon kunnen.

Alleen bij een variant per stuk op een basisdeeg met een stuksgewicht. Bestaande producten
volgen niet mee: het productgewicht typt de bakker zelf (``product_voorstel`` geeft alleen een
voorstel bij koppelen of aanmaken).
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING

from recipes.constants import ComponentRole
from recipes.models import RecipeComposition

if TYPE_CHECKING:
    from recipes.models import Recipe

_D100 = Decimal("100")
_CENT = Decimal("0.01")
_MARGE = Decimal("0.05")


def _verliesfactor(recipe: Recipe) -> Decimal:
    from recipes.services.calc.verlies import verliesfactor
    from recipes.services.recipe_calc import resolve_recipe_loss

    productie, bak = resolve_recipe_loss(recipe)
    return verliesfactor(productie, bak)


def basisdeeg_rest(recipe: Recipe) -> RecipeComposition | None:
    """De basisdeeg-koppeling als rest (geen percentage en geen gewicht), anders None."""
    koppel = (
        RecipeComposition.objects.filter(parent_recipe=recipe, role=ComponentRole.BASISDEEG)
        .select_related("child_recipe")
        .first()
    )
    if koppel is None or koppel.percentage is not None or koppel.amount_grams is not None:
        return None
    return koppel


def _basis_bij_doel(recipe: Recipe, basis_id: int, aantal: int, doel: Decimal) -> Decimal:
    """Het gewicht van het basisdeeg in de motoruitkomst van *recipe* bij doeldeeg *doel*."""
    from recipes.services.recipe_calc import calculate, resolve_recipe_loss

    productie, bak = resolve_recipe_loss(recipe)
    stuk = recipe.final_weight or _D100
    uitkomst = calculate(recipe, aantal, Decimal(stuk), productie, bak, doel_deeg=doel)
    extra = Decimal("0")
    for comp in uitkomst.components:
        if comp.recipe_id == recipe.id and not comp.parent_recipe_id:
            extra += sum((ing.grams for ing in comp.ingredients), Decimal("0"))
    from recipes.services.calc.batch_vullen import motor_koppelgewichten

    for kind_id, gram in motor_koppelgewichten(uitkomst, recipe.id).items():
        if kind_id != basis_id:
            extra += gram
    return Decimal(uitkomst.total_dough_weight) - extra


def _rekenbaar(recipe: Recipe) -> RecipeComposition | None:
    if recipe.batch_invoer or not recipe.final_weight:
        return None
    return basisdeeg_rest(recipe)


def basisdeel(recipe: Recipe) -> Decimal | None:
    """Het gewicht van het basisdeeg in de batch van een variant per stuk, anders None."""
    from recipes.services.doeldeeg import doeldeeg

    koppel = _rekenbaar(recipe)
    doel = doeldeeg(recipe)
    if koppel is None or not doel:
        return None
    try:
        return _basis_bij_doel(recipe, koppel.child_recipe_id, recipe.default_quantity or 1, doel)
    except (ValueError, ZeroDivisionError):
        return None


def deeg_voor_opslag(recipe: Recipe) -> Decimal | None:
    """Het deeg dat bij een opslag moet blijven als het recept daarna een variant per stuk is.

    Was het al een variant: het basisdeeg in de batch (``basisdeel``). Wordt het er nu een (een
    kopie van Broodje aap krijgt het basisdeeg en noten): het hele deeg van vóór de opslag, want
    dat wordt het basisdeeg; de noten komen erbij. ``leg_variantgewicht_vast`` doet alleen iets
    als het recept na de opslag een variant per stuk op een basisdeeg is.
    """
    # audit: geen gebruikersactie - alleen lezen
    from recipes.services.doeldeeg import doeldeeg

    if recipe.batch_invoer:
        return None
    if basisdeeg_rest(recipe) is not None:
        return basisdeel(recipe)
    return doeldeeg(recipe)


def variant_stuksgewicht(recipe: Recipe, deeg: Decimal) -> Decimal | None:
    """Het stuksgewicht (gebakken) waarbij het basisdeeg in de batch *deeg* gram weegt.

    None als het recept geen variant per stuk op een basisdeeg is of de motor het niet kan
    doorrekenen.
    """
    koppel = _rekenbaar(recipe)
    if koppel is None or deeg <= 0:
        return None
    aantal = recipe.default_quantity or 1
    # De motor rekent de rest-koppeling lineair: basisdeeg = a + b x doel (extra's in procenten
    # groeien mee, vaste gewichten niet). Twee punten geven het doel waarbij het deeg past.
    try:
        b1 = _basis_bij_doel(recipe, koppel.child_recipe_id, aantal, deeg)
        b2 = _basis_bij_doel(recipe, koppel.child_recipe_id, aantal, deeg * 2)
    except (ValueError, ZeroDivisionError):
        return None
    helling = (b2 - b1) / deeg
    if helling <= 0:
        return None
    doel = deeg + (deeg - b1) / helling
    stuk = doel / (aantal * _verliesfactor(recipe))
    if stuk <= 0:
        return None
    return stuk.quantize(_CENT, rounding=ROUND_HALF_UP)


def leg_variantgewicht_vast(recipe: Recipe, deeg: Decimal | None) -> bool:
    """Zet het stuksgewicht zo dat het basisdeeg *deeg* blijft wegen. True als het veranderde.

    *deeg* is ``basisdeel`` van vóór de wijziging: een extra erbij of eraf verandert het stuk,
    niet het deeg.
    """
    # audit: geen gebruikersactie - gevolg van de opslag die zelf gelogd wordt
    if deeg is None:
        return False
    stuk = variant_stuksgewicht(recipe, deeg)
    # Afronding van de motor (twee decimalen per regel) is geen wijziging: opslaan zonder
    # wijziging verandert niets (ADR-0027).
    if stuk is None or abs(Decimal(recipe.final_weight or 0) - stuk) < _MARGE:
        return False
    recipe.final_weight = stuk
    recipe.save(update_fields=["final_weight", "updated_at"])
    return True


def gewicht_voorstel(recipe: Recipe) -> dict[str, int | None]:
    """Het voorstel voor het productgewicht bij koppelen of aanmaken op een variant.

    Het stuksgewicht van de variant (gebakken, hele grammen) en wat je dan per stuk afweegt.
    Alleen bij een variant per stuk op een basisdeeg (``is_variant`` geannoteerd of opgezocht);
    anders allebei None en houdt het product zijn eigen gewicht. Het product verandert hier niet:
    het formulier stelt voor, de bakker beslist.
    """
    # audit: geen gebruikersactie - alleen lezen
    leeg: dict[str, int | None] = {"voorstel_gewicht": None, "voorstel_afwegen": None}
    is_variant = getattr(recipe, "is_variant", None)
    if is_variant is None:
        is_variant = basisdeeg_rest(recipe) is not None
    if not is_variant or recipe.batch_invoer or not recipe.final_weight:
        return leeg
    stuk = Decimal(recipe.final_weight)
    return {
        "voorstel_gewicht": int(stuk.quantize(Decimal("1"), rounding=ROUND_HALF_UP)),
        "voorstel_afwegen": int(
            (stuk * _verliesfactor(recipe)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        ),
    }

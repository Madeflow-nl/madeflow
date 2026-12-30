"""
Recipe creation service.

Handles creating simple recipes and composed recipes with components.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from core.models import Tenant
from recipes.constants import ComponentRole, IngredientCategory, guess_category
from recipes.models import (
    PreparationStep,
    Recipe,
    RecipeCategory,
    RecipeComposition,
    RecipeIngredient,
)
from recipes.services.calc.pas_toe.vorm import MEEL_NODIG
from recipes.services.calc.rekenwijze import leg_rekenwijze_vast
from recipes.services.ingredient_crud import get_or_create_ingredient
from recipes.services.recipe_components_normalize import normalize_components


@dataclass
class IngredientInput:
    """Input data for a recipe ingredient."""

    ingredient_name: str
    percentage: Decimal | None = None
    amount_grams: Decimal | None = None
    input_mode: str = "pct"
    is_flour: bool | None = None  # None = auto-detect from category
    is_weekwater: bool = False  # bakker markeert; telt niet mee voor werkende hydratatie
    display_order: int = 0


@dataclass
class NewRecipeData:
    """Data for creating a new child recipe inline."""

    name: str
    ingredients: list[IngredientInput]
    prep_time_hours: int | None = None
    components: list[ComponentInput] | None = None
    preparation_steps: list[dict[str, Any]] | None = None


@dataclass
class ComponentInput:
    """Input data for a recipe component."""

    child_recipe_id: int | None = None
    new_recipe_data: NewRecipeData | None = None
    role: str = "voorbereiding"
    # None = niet meegegeven: bij een bestaande koppeling blijft de vlag die er stond.
    is_main_dough_ingredient: bool | None = False
    display_order: int = 0
    amount_grams: Decimal | None = None
    percentage: Decimal | None = None
    # Alleen van het receptscherm, bij een koppel dat de kiezer net koppelde: True als de bakker
    # het getal typte, False als het scherm geen getal van de bakker heeft. None = niet gezegd
    # (import, agent, kale API): dan geldt alleen of er een getal is.
    gewicht_getypt: bool | None = None


class CircularReferenceError(Exception):
    """Raised when a circular reference is detected in recipe composition."""

    pass


MAX_NESTING_DEPTH = 5


class RecipeNestingTooDeepError(Exception):
    """Raised when component nesting exceeds MAX_NESTING_DEPTH.

    Single source of truth for the depth-cap. Frontend, serializer en service
    delen deze constante via import. ADR-0002 regel 2: business rule in twee
    lagen — serializer voor UX-foutmelding aan de buitendeur, service als
    fail-closed vangnet voor callers die de serializer overslaan (shell,
    management commands, bulk imports, tests).
    """

    pass


def _components_depth(components: list[ComponentInput] | None) -> int:
    """Bereken de maximale nesting-diepte van een components-tree.

    Plat (alleen child_recipe_id of leaf new_recipe zonder eigen components)
    = 1. Elke geneste new_recipe.components-laag telt 1 op.
    """
    if not components:
        return 0
    max_below = 0
    for c in components:
        if c.new_recipe_data and c.new_recipe_data.components:
            d = _components_depth(c.new_recipe_data.components)
            if d > max_below:
                max_below = d
    return 1 + max_below


def enforce_nesting_depth_cap(components: list[ComponentInput] | None) -> None:
    """Fail-closed: raise als de nesting-diepte MAX_NESTING_DEPTH overschrijdt.

    Aanroepen vanuit elke service die een components-tree consumeert
    (create_recipe_with_components, _recreate_components).
    """
    if _components_depth(components) > MAX_NESTING_DEPTH:
        raise RecipeNestingTooDeepError(
            _("Recept-nesting te diep (max %(max)s niveaus)") % {"max": MAX_NESTING_DEPTH}
        )


def validate_no_circular_ref(parent_id: int, child_id: int, tenant: Tenant) -> None:
    """
    Validate that adding child_id as component of parent_id won't create a cycle.

    Recursively checks if parent_id appears anywhere in child_id's component tree.

    Args:
        parent_id: The ID of the parent recipe
        child_id: The ID of the child recipe to add
        tenant: Tenant scope for recipe lookup

    Raises:
        CircularReferenceError: If adding this component would create a cycle
    """
    if parent_id == child_id:
        raise CircularReferenceError(f"Cannot add recipe {child_id} as component of itself")

    # Check if parent appears in child's component tree
    child_recipe = Recipe.objects.get(pk=child_id, tenant=tenant)
    _check_descendants(parent_id, child_recipe)


def _check_descendants(target_id: int, recipe: Recipe, path: frozenset[int] = frozenset()) -> None:
    """Recursively check if target_id appears in recipe's component tree.

    Fail-closed op kapotte legacy-data: `path` is de keten van dit pad
    (pad-gebaseerd, dus een gedeeld subrecept dat twee keer in de boom zit
    is GEEN cyclus), en de diepte-grens vangt pathologische ketens. Zonder
    deze guards recurseerde de walker oneindig op een al-bestaande cyclus
    (RecursionError -> 500).
    """
    if recipe.pk in path:
        raise CircularReferenceError(
            _("Bestaande cyclus in de recept-boom gevonden bij recept %(id)s") % {"id": recipe.pk}
        )
    if len(path) > MAX_NESTING_DEPTH + 1:
        raise CircularReferenceError(
            _("Recept-boom dieper dan de limiet (max %(max)s niveaus)") % {"max": MAX_NESTING_DEPTH}
        )
    child_path = path | {recipe.pk}
    for composition in recipe.components.select_related("child_recipe"):
        if composition.child_recipe_id == target_id:
            raise CircularReferenceError(
                f"Circular reference: recipe {target_id} is already a descendant"
            )
        _check_descendants(target_id, composition.child_recipe, child_path)


def _compute_flour_grams(
    tenant: Tenant,
    ingredients: list[IngredientInput],
) -> Decimal:
    """Compute flour basis (sum of grams for flour ingredients).

    Used to convert gram-mode inputs to baker's percentages.
    Resolves is_flour per ingredient: explicit flag > category auto-detect.
    """
    flour_grams = Decimal("0")
    for ing in ingredients:
        if ing.amount_grams is None:
            continue
        name = ing.ingredient_name.strip() if ing.ingredient_name else ""
        if not name:
            continue
        if ing.is_flour is not None:
            is_flour = ing.is_flour
        else:
            is_flour = guess_category(name) == IngredientCategory.BLOEM
        if is_flour:
            flour_grams += ing.amount_grams
    return flour_grams


def _validate_flour_percentages(ingredients: list[IngredientInput]) -> None:
    """Validate that flour percentages sum to ~100% in pct-mode recipes.

    Only validates when there are flour ingredients with percentages.
    Uses ±1% tolerance to handle JS floating-point rounding.
    """
    flour_pct = Decimal("0")
    has_flour_pct = False

    for ing in ingredients:
        if ing.input_mode != "pct":
            continue
        if ing.is_flour is True:
            is_flour = True
        elif ing.is_flour is None:
            is_flour = guess_category(ing.ingredient_name) == IngredientCategory.BLOEM
        else:
            is_flour = False

        if is_flour and ing.percentage is not None:
            flour_pct += ing.percentage
            has_flour_pct = True

    if not has_flour_pct:
        return

    if flour_pct < Decimal("99") or flour_pct > Decimal("101"):
        raise ValidationError(
            _("Bloem-percentages moeten optellen tot 100%%, nu %(pct)s%%") % {"pct": flour_pct}
        )


def _validate_basisdeeg_constraints(
    ingredients: list[IngredientInput] | None,
    components: list[ComponentInput] | None,
) -> None:
    """Valideer basisdeeg-compositie constraints.

    Regel: maximaal 1 basisdeeg-compositie per recept.

    Eigen ingrediënten NAAST een basisdeeg zijn toegestaan — de wizard
    ondersteunt expliciet het pattern "wrapper + eigen toevoegingen"
    (bijv. Rozijnenbrood wrapt Zondag als basisdeeg en voegt "Gewelde
    rozijnen" toe aan het hoofddeeg). Vorige constraint "geen eigen
    ingredienten bij basisdeeg" is verwijderd in COMMIT_4+.
    """
    if not components:
        return

    basisdeeg_count = sum(1 for c in components if c.role == "basisdeeg")

    if basisdeeg_count > 1:
        raise ValidationError(_("Een recept mag maximaal één basisdeeg-compositie hebben."))


def controleer_naam_vrij(tenant: Tenant, name: str, behalve_pk: int | None = None) -> None:
    """Weiger een receptnaam die al bestaat (ook in het archief), met een nette melding.

    De database dwingt (tenant, name) uniek af; zonder deze controle wordt dat een 500.
    """
    bestaand = Recipe.objects.filter(tenant=tenant, name=name)
    if behalve_pk is not None:
        bestaand = bestaand.exclude(pk=behalve_pk)
    recept = bestaand.only("is_active").first()
    if recept is None:
        return
    if recept.is_active:
        raise ValidationError(
            _("Er is al een recept met de naam '%(naam)s'. Kies een andere naam.") % {"naam": name}
        )
    raise ValidationError(
        _(
            "Er staat al een recept met de naam '%(naam)s' in het archief. Kies een andere naam of haal dat recept terug."
        )
        % {"naam": name}
    )


def _resolve_category(
    tenant: Tenant,
    category_id: int | None,
    category_name: str | None,
) -> RecipeCategory | None:
    """Resolve category from ID or name."""
    if category_id:
        return RecipeCategory.objects.filter(pk=category_id, tenant=tenant).first()
    if category_name:
        return RecipeCategory.objects.filter(tenant=tenant, name__iexact=category_name).first()
    return None


def create_recipe(
    tenant: Tenant,
    name: str,
    ingredients: list[IngredientInput],
    prep_time_hours: int | None = None,
    final_weight: Decimal | None = None,
    production_loss: Decimal | None = None,
    bake_loss: Decimal | None = None,
    default_quantity: int = 1,
    notes: str = "",
    category_id: int | None = None,
    category_name: str | None = None,
    preparation_steps: list[dict[str, Any]] | None = None,
    getypte_batch: bool = True,
    via_vorm: bool = True,
    batch_g: Decimal | None = None,
    per_stuk: bool = False,
    import_vangnet: bool = False,
) -> Recipe:
    """
    Create a simple recipe with ingredients.

    Args:
        tenant: The tenant to create the recipe for
        name: Recipe name
        ingredients: List of IngredientInput objects
        prep_time_hours: Preparation time in hours
        final_weight: Final weight (after baking) in grams
        production_loss: Override productieverlies %
        bake_loss: Override bakverlies %
        default_quantity: Default batch-grootte (aantal stuks), min 1
        notes: Recipe notes
        category_id: Optional category ID
        category_name: Optional category name (fallback if no ID)
        preparation_steps: Optional list of step dicts
        batch_g: De batch zoals getypt (import, R11b); zonder: de standaardbatch
        per_stuk: De bakker koos per stuk (besluit productowner 8 dec, 5a): het recept blijft per stuk,
            de batch is de som van de getypte grammen (``per_stuk_stand``)

    Returns:
        The created Recipe instance

    Raises:
        ValidationError: If flour percentages don't sum to ~100%
    """
    _validate_flour_percentages(ingredients)
    getypte_batch, batch_g = per_stuk_stand(per_stuk, getypte_batch, batch_g, ingredients, [])

    with transaction.atomic():
        recipe = Recipe.objects.create(
            tenant=tenant,
            name=name,
            prep_time_hours=prep_time_hours,
            final_weight=final_weight,
            batch_g=batch_g,
            production_loss=production_loss,
            bake_loss=bake_loss,
            default_quantity=default_quantity,
            notes=notes,
            category=_resolve_category(tenant, category_id, category_name),
        )

        _vul_nieuw_recept(
            recipe, tenant, ingredients, [], final_weight, getypte_batch, via_vorm, import_vangnet
        )

        if preparation_steps:
            save_preparation_steps(recipe, preparation_steps)
        return recipe


def _vul_nieuw_recept(
    recipe: Recipe,
    tenant: Tenant,
    ingredients: list[IngredientInput],
    components: list[ComponentInput],
    final_weight: Decimal | None,
    getypte_batch: bool,
    via_vorm: bool = True,
    import_vangnet: bool = False,
) -> None:
    """Regels en koppels van een nieuw recept via de vorm (R11a); de import beslist zelf over per
    batch (``getypte_batch=False``). Een deeg dat niet eenduidig is neemt de oude rij-aanmaak en
    wordt daarna geweigerd (productowner 9 dec "1a"), behalve bij de import met een subrecept zonder
    getal (*import_vangnet*, tot de import het koppelgewicht zelf uitrekent, R15/R7c)."""
    per_batch = getypte_batch and _getypte_batch(ingredients, components, final_weight)
    # Een nieuwe variant (basisdeeg) heeft nog geen tak voor aanmaken: de oude rij-aanmaak.
    variant = any(c.role == ComponentRole.BASISDEEG for c in components)
    if (
        via_vorm
        and not variant
        and _maak_als_vorm(
            recipe, tenant, ingredients, components, per_batch=per_batch, stuk=final_weight
        )
    ):
        return
    flour_grams = _compute_flour_grams(tenant, ingredients)
    for ing_input in ingredients:
        _create_recipe_ingredient(tenant, recipe, ing_input, flour_grams=flour_grams)
    for comp_input in components:
        child_recipe = _resolve_child_recipe(tenant, recipe.id, comp_input)
        if child_recipe is not None:
            _create_composition(recipe, child_recipe, comp_input, flour_grams=flour_grams)
    leg_rekenwijze_vast(recipe)
    if not recipe.rekenwijze and (ingredients or components):
        # Nooit een deeg zonder rekenwijze aanmaken (productowner 9 dec "1a"): zoals opslaan van een
        # bestaand recept weigert, weigert aanmaken; de transactie draait alles terug.
        zonder_getal = any(
            c.role != ComponentRole.BASISDEEG and c.amount_grams is None and c.percentage is None
            for c in components
        )
        if not (zonder_getal and import_vangnet):
            raise ValidationError(
                _ZONDER_GETAL if zonder_getal else f"{MEEL_NODIG} {_MEEL_OF_GRAM}"
            )
    if per_batch:
        _per_batch_oude_weg(recipe)


# Wat de bakker kan doen als aanmaken weigert (bakkerstaal, naast MEEL_NODIG).
_MEEL_OF_GRAM = "Zet een meelregel in het recept, of typ elke regel in gram."
_ZONDER_GETAL = (
    "Geef elk subrecept een gewicht of een percentage; zonder getal is het recept niet te rekenen."
)


def _per_batch_oude_weg(recipe: Recipe) -> None:
    """Alleen voor een deeg dat niet eenduidig is (oude rij-aanmaak, tot R7c): per batch, het
    stuksgewicht volgt uit de getypte grammen; blijft per stuk als dat niet geldig af te leiden is.
    """
    from recipes.services.batch_yield import derive_final_weight
    from recipes.services.doeldeeg import variant_met_eigen_regels

    if variant_met_eigen_regels(recipe):
        return
    recipe.batch_invoer = True
    try:
        recipe.final_weight = derive_final_weight(recipe)
    except ValidationError:
        recipe.batch_invoer = False
        return
    recipe.save(update_fields=["batch_invoer", "final_weight", "updated_at"])


def som_van_de_grammen(
    ingredients: list[IngredientInput], components: list[ComponentInput]
) -> Decimal | None:
    """De batch zoals getypt: de som van de grammen als elke regel en elk voordeeg een gewicht
    heeft (import R11b, nieuw per stuk 5a). Anders None; het recept krijgt dan de standaardbatch."""
    gewichten = [i.amount_grams for i in ingredients] + [c.amount_grams for c in components]
    if not gewichten or any(g is None for g in gewichten):
        return None
    totaal = sum((g for g in gewichten if g is not None), Decimal("0"))
    return totaal if totaal > 0 else None


def per_stuk_stand(
    per_stuk: bool,
    getypte_batch: bool,
    batch_g: Decimal | None,
    ingredients: list[IngredientInput],
    components: list[ComponentInput],
) -> tuple[bool, Decimal | None]:
    """``(getypte_batch, batch_g)`` voor de aanmaakservices. Per stuk (besluit productowner 8 dec, 5a):
    geen getypte batch (het recept blijft per stuk) en de batch is de som van de grammen; het
    aantal is het getypte ``default_quantity``. Anders onveranderd."""
    if not per_stuk:
        return getypte_batch, batch_g
    regels = [i for i in ingredients if i.ingredient_name and i.ingredient_name.strip()]
    return False, batch_g if batch_g is not None else som_van_de_grammen(regels, components)


def _getypte_batch(
    ingredients: list[IngredientInput],
    components: list[ComponentInput],
    final_weight: Decimal | None,
) -> bool:
    """Een nieuw recept zonder stuk waarvan elke regel en koppeling een gewicht heeft: de getypte
    grammen zijn de batch (per batch, besluit sessie-manager 5 dec 2026; was
    ``doeldeeg.leg_getypte_batch_vast``, nu tak ``ZetPerBatch`` via de vorm). Niet bij een basisdeeg (een variant blijft per stuk).
    """
    regels = [i for i in ingredients if i.ingredient_name and i.ingredient_name.strip()]
    if final_weight or not (regels or components):
        return False
    if any(c.role == ComponentRole.BASISDEEG for c in components):
        return False
    alle = [i.amount_grams for i in regels] + [c.amount_grams for c in components]
    gewichten = [g for g in alle if g is not None]
    return len(gewichten) == len(alle) and sum(gewichten, Decimal(0)) > 0


def _invoerstand_uit_invoer(recipe: Recipe, ingredients: list[IngredientInput]) -> None:
    """De invoerstand per regel (gram of %) is hoe de bakker typte, geen getal: uit de invoer."""
    stand = {i.display_order: i.input_mode for i in ingredients if i.input_mode}
    if not stand:
        return
    rijen = [
        rij
        for rij in RecipeIngredient.objects.filter(recipe=recipe).only(
            "pk", "display_order", "input_mode"
        )
        if stand.get(rij.display_order) not in (None, rij.input_mode)
    ]
    for rij in rijen:
        rij.input_mode = stand[rij.display_order]
    if rijen:
        RecipeIngredient.objects.bulk_update(rijen, ["input_mode"])


def _maak_als_vorm(
    recipe: Recipe,
    tenant: Tenant,
    ingredients: list[IngredientInput],
    components: list[ComponentInput],
    *,
    per_batch: bool,
    stuk: Decimal | None = None,
) -> bool:
    """Het nieuwe (lege) recept krijgt zijn regels en koppels via de structuuropslag van het
    scherm (``pas_toe`` en ``schrijf_vorm``, R11a): per regel één getal, de batch zoals getypt.
    False als het deeg niet eenduidig is; de aanroeper neemt dan de oude weg (tot R7c)."""
    from dataclasses import replace

    from recipes.services.calc.pas_toe import pas_toe
    from recipes.services.calc.pas_toe.batch import batch_uit_stuk
    from recipes.services.calc.pas_toe.lezen import vorm_van
    from recipes.services.calc.pas_toe.opslag import NietEenduidig, sla_structuur_op
    from recipes.services.calc.pas_toe.vorm import Geweigerd, ZetBatch, ZetPerBatch
    from recipes.services.calc.schrijf import schrijf_vorm

    # Lege rijen (geen naam, of geen getal) slaat aanmaken over, zoals voorheen.
    ingredients = [
        i
        for i in ingredients
        if i.ingredient_name
        and i.ingredient_name.strip()
        and not (i.percentage is None and i.amount_grams is None)
    ]
    sid = transaction.savepoint()
    try:
        vorm = sla_structuur_op(recipe, tenant, ingredients, components, {})
    except NietEenduidig:
        transaction.savepoint_rollback(sid)
        return False
    transaction.savepoint_commit(sid)
    _invoerstand_uit_invoer(recipe, ingredients)
    # Zoals de oude rij-aanmaak (_create_recipe_ingredient): de gebruikte ingrediënten zijn net
    # gebruikt (volgorde in de ingrediëntkiezer).
    from recipes.models import Ingredient

    Ingredient.objects.filter(
        pk__in=recipe.recipe_ingredients.values_list("ingredient_id", flat=True),
        tenant__pk=recipe.tenant_id,
    ).update(last_used_at=timezone.now())
    recipe.refresh_from_db()
    if stuk and not per_batch:
        # Met een stuk is de batch aantal x stuk x verlies (zoals voorheen); de grammen gaven het %.
        # De schrijver zet de batch, het stuk volgt (R16c): geen stuksgewicht naar pas_toe.
        huidig = vorm_van(recipe)
        productieverlies, bakverlies = huidig.verlies()
        nieuw = pas_toe(
            huidig, ZetBatch(batch_uit_stuk(huidig.aantal, stuk, productieverlies, bakverlies))
        )
        if not isinstance(nieuw, Geweigerd):
            schrijf_vorm(recipe, nieuw, alleen_recept=True)
            recipe.refresh_from_db()
    if per_batch:
        huidig = vorm_van(recipe)
        if not vorm.batch_g:
            gram = sum((i.amount_grams or Decimal(0) for i in ingredients), Decimal(0))
            gram += sum((c.amount_grams or Decimal(0) for c in components), Decimal(0))
            huidig = replace(huidig, batch_g=gram)
        nieuw = pas_toe(huidig, ZetPerBatch(True))
        if not isinstance(nieuw, Geweigerd):
            schrijf_vorm(recipe, nieuw, alleen_recept=True)
            recipe.refresh_from_db()
    return True


def _create_recipe_ingredient(
    tenant: Tenant,
    recipe: Recipe,
    ing_input: IngredientInput,
    flour_grams: Decimal | None = None,
) -> RecipeIngredient | None:
    """
    Create a RecipeIngredient from IngredientInput.

    When flour_grams is provided and the ingredient uses gram-mode,
    percentage is calculated as (amount_grams / flour_grams) * 100.
    For pct-mode, amount_grams is set to None.

    Returns None if the ingredient should be skipped (empty name or no values).
    """
    ing_name = ing_input.ingredient_name.strip() if ing_input.ingredient_name else ""
    if not ing_name:
        return None

    # Skip if no percentage and no amount
    if ing_input.percentage is None and ing_input.amount_grams is None:
        return None

    # Get or create ingredient. Hoofdletter-/spelling-ongevoelig (zoals recipe_update):
    # "water"/"Water" -> hetzelfde record, zodat een import-bevestiging geen dubbel
    # ingredient maakt. Nieuw = categorie, allergenen en NEVO-voeding via de gedeelde
    # helper, precies zoals het kennisbank-pad.
    ingredient, _created = get_or_create_ingredient(tenant, ing_name)

    # Update last_used_at
    ingredient.last_used_at = timezone.now()
    ingredient.save(update_fields=["last_used_at"])

    # Use is_flour from input if explicitly set, otherwise auto-detect from category
    if ing_input.is_flour is not None:
        is_flour = ing_input.is_flour
    else:
        is_flour = ingredient.category == IngredientCategory.BLOEM

    # Compute percentage from grams when missing
    percentage = ing_input.percentage
    amount_grams = ing_input.amount_grams

    if amount_grams is not None and percentage is None:
        # Gram-invoer zonder percentage: bereken uit bloem-basis
        if flour_grams and flour_grams > 0:
            percentage = (amount_grams / flour_grams * Decimal("100")).quantize(
                Decimal("0.0001"), rounding=ROUND_HALF_UP
            )

    return RecipeIngredient.objects.create(
        recipe=recipe,
        ingredient=ingredient,
        percentage=percentage,
        amount_grams=amount_grams,
        input_mode=ing_input.input_mode,
        is_flour=is_flour,
        is_weekwater=ing_input.is_weekwater,
        display_order=ing_input.display_order,
    )


def create_composed_recipe(
    tenant: Tenant,
    name: str,
    components: list[ComponentInput],
    final_weight: Decimal | None = None,
    production_loss: Decimal | None = None,
    bake_loss: Decimal | None = None,
    default_quantity: int = 1,
    notes: str = "",
    category_id: int | None = None,
    category_name: str | None = None,
    preparation_steps: list[dict[str, Any]] | None = None,
    getypte_batch: bool = True,
    via_vorm: bool = True,
    batch_g: Decimal | None = None,
    per_stuk: bool = False,
    import_vangnet: bool = False,
) -> Recipe:
    """
    Create a composed recipe with components.

    Components can reference existing recipes or define new recipes inline.

    Args:
        tenant: The tenant to create the recipe for
        name: Recipe name
        components: List of ComponentInput objects
        final_weight: Final weight (after baking) in grams
        production_loss: Override productieverlies %
        bake_loss: Override bakverlies %
        notes: Recipe notes
        category_id: Optional category ID
        category_name: Optional category name (fallback if no ID)
        preparation_steps: Optional list of step dicts
        batch_g: De batch zoals getypt (import, R11b); zonder: de standaardbatch

    Returns:
        The created Recipe instance

    Raises:
        CircularReferenceError: If a component would create a circular reference
        ValidationError: If basisdeeg constraints are violated
        RecipeNestingTooDeepError: If nesting exceeds MAX_NESTING_DEPTH
    """
    _validate_basisdeeg_constraints(None, components)
    enforce_nesting_depth_cap(components)
    getypte_batch, batch_g = per_stuk_stand(per_stuk, getypte_batch, batch_g, [], components)

    with transaction.atomic():
        parent_recipe = Recipe.objects.create(
            tenant=tenant,
            name=name,
            final_weight=final_weight,
            batch_g=batch_g,
            production_loss=production_loss,
            bake_loss=bake_loss,
            default_quantity=default_quantity,
            notes=notes,
            category=_resolve_category(tenant, category_id, category_name),
        )

        # Server-vangnet: laat overbodige/dubbele top-level subrecept-koppelingen stil vallen.
        components = normalize_components(components, tenant)
        _vul_nieuw_recept(
            parent_recipe,
            tenant,
            [],
            components,
            final_weight,
            getypte_batch,
            via_vorm,
            import_vangnet,
        )

        if preparation_steps:
            save_preparation_steps(parent_recipe, preparation_steps)
        return parent_recipe


def save_preparation_steps(recipe: Recipe, steps_data: list[dict[str, Any]]) -> None:
    """Delete existing preparation steps and recreate from data."""
    recipe.preparation_steps.all().delete()
    for idx, step_data in enumerate(steps_data):
        instruction = step_data.get("instruction", "").strip()
        if not instruction:
            continue
        PreparationStep.objects.create(
            recipe=recipe,
            instruction=instruction,
            duration_minutes=step_data.get("duration_minutes"),
            temperature=step_data.get("temperature"),
            display_order=idx,
        )


_ROLE_CATEGORY_MAP = {
    "voorbereiding": "Voordeeg",
    "afwerking": "Afwerking",
}


def _assign_category_from_role(recipe: Recipe, role: str, tenant: Tenant) -> None:
    """Set recipe category based on component role, if not already set."""
    if recipe.category is not None:
        return
    category_name = _ROLE_CATEGORY_MAP.get(role)
    if not category_name:
        return

    category = RecipeCategory.objects.filter(tenant=tenant, name__iexact=category_name).first()
    if category:
        recipe.category = category
        recipe.save(update_fields=["category"])


def _resolve_child_recipe(
    tenant: Tenant,
    parent_id: int,
    comp_input: ComponentInput,
) -> Recipe | None:
    """Resolve a ComponentInput to a child Recipe, creating inline if needed."""
    if comp_input.child_recipe_id is not None:
        validate_no_circular_ref(parent_id, comp_input.child_recipe_id, tenant)
        return Recipe.objects.get(pk=comp_input.child_recipe_id, tenant=tenant)

    if comp_input.new_recipe_data is not None:
        nrd = comp_input.new_recipe_data
        if nrd.components:
            # Nested: new recipe has its own sub-components
            child = create_recipe_with_components(
                tenant=tenant,
                name=nrd.name,
                ingredients=nrd.ingredients,
                components=nrd.components,
                prep_time_hours=nrd.prep_time_hours,
            )
        else:
            child = create_recipe(
                tenant=tenant,
                name=nrd.name,
                ingredients=nrd.ingredients,
                prep_time_hours=nrd.prep_time_hours,
            )
        # Save preparation steps for new child recipe
        if nrd.preparation_steps:
            save_preparation_steps(child, nrd.preparation_steps)

        # Auto-assign category based on component role
        _assign_category_from_role(child, comp_input.role, tenant)

        return child

    return None


def create_recipe_with_components(
    tenant: Tenant,
    name: str,
    ingredients: list[IngredientInput] | None = None,
    components: list[ComponentInput] | None = None,
    final_weight: Decimal | None = None,
    production_loss: Decimal | None = None,
    bake_loss: Decimal | None = None,
    default_quantity: int = 1,
    notes: str = "",
    prep_time_hours: int | None = None,
    category_id: int | None = None,
    category_name: str | None = None,
    preparation_steps: list[dict[str, Any]] | None = None,
    getypte_batch: bool = True,
    via_vorm: bool = True,
    batch_g: Decimal | None = None,
    per_stuk: bool = False,
    import_vangnet: bool = False,
) -> Recipe:
    """
    Create a recipe with both its own ingredients AND components.

    This is the new flow where the parent recipe IS the main dough (has its own
    ingredients) and can also have components (voordegen, afwerking, etc).

    Args:
        tenant: The tenant to create the recipe for
        name: Recipe name
        ingredients: List of IngredientInput for the parent's own ingredients (main dough)
        components: List of ComponentInput for linked/new child recipes
        final_weight: Final weight (after baking) in grams
        production_loss: Override productieverlies %
        bake_loss: Override bakverlies %
        notes: Recipe notes
        prep_time_hours: Prep time in hours (for nested sub-recipes)
        category_id: Optional category ID
        category_name: Optional category name (fallback if no ID)
        preparation_steps: Optional list of step dicts
        batch_g: De batch zoals getypt (import, R11b); zonder: de standaardbatch

    Returns:
        The created Recipe instance

    Raises:
        CircularReferenceError: If a component would create a circular reference
        ValidationError: If flour percentages don't sum to ~100% or basisdeeg constraints violated
        RecipeNestingTooDeepError: If nesting exceeds MAX_NESTING_DEPTH
    """
    _validate_basisdeeg_constraints(ingredients, components)
    enforce_nesting_depth_cap(components)

    if ingredients:
        _validate_flour_percentages(ingredients)
    getypte_batch, batch_g = per_stuk_stand(
        per_stuk, getypte_batch, batch_g, ingredients or [], components or []
    )

    with transaction.atomic():
        parent_recipe = Recipe.objects.create(
            tenant=tenant,
            name=name,
            final_weight=final_weight,
            batch_g=batch_g,
            production_loss=production_loss,
            bake_loss=bake_loss,
            default_quantity=default_quantity,
            notes=notes,
            prep_time_hours=prep_time_hours,
            category=_resolve_category(tenant, category_id, category_name),
        )

        # Server-vangnet: laat overbodige/dubbele top-level subrecept-koppelingen stil vallen.
        components = normalize_components(components, tenant) if components else []
        _vul_nieuw_recept(
            parent_recipe,
            tenant,
            ingredients or [],
            components,
            final_weight,
            getypte_batch,
            via_vorm,
            import_vangnet,
        )

        if preparation_steps:
            save_preparation_steps(parent_recipe, preparation_steps)
        return parent_recipe


def _create_composition(
    parent_recipe: Recipe,
    child_recipe: Recipe,
    comp_input: ComponentInput,
    flour_grams: Decimal | None = None,
) -> RecipeComposition:
    """Create a RecipeComposition, computing percentage from grams when needed.

    If percentage is not provided but amount_grams is, and flour_grams > 0,
    percentage is calculated as (amount_grams / flour_grams) * 100.
    If only percentage is provided (pct-mode), amount_grams is set to None.
    """
    percentage = comp_input.percentage
    amount_grams = comp_input.amount_grams

    if percentage is None and amount_grams is not None:
        # Gram-invoer: bereken percentage
        if flour_grams and flour_grams > 0:
            percentage = (amount_grams / flour_grams * Decimal("100")).quantize(
                Decimal("0.0001"), rounding=ROUND_HALF_UP
            )
    elif percentage is not None and amount_grams is None:
        # Pct-invoer: amount_grams blijft None
        pass

    return RecipeComposition.objects.create(
        parent_recipe=parent_recipe,
        child_recipe=child_recipe,
        role=comp_input.role,
        # Een basisdeeg is nooit een hoofddeeg-ingrediënt (de vlag wordt voor die rol nergens
        # gelezen); het scherm stuurde hem wel aan, de basisdeeg-service uit. Eén vaste waarde,
        # anders wisselt hij bij elke opslag (ruis in receptversies, 26 nov 2026).
        is_main_dough_ingredient=(
            bool(comp_input.is_main_dough_ingredient) and comp_input.role != "basisdeeg"
        ),
        display_order=comp_input.display_order,
        amount_grams=amount_grams,
        percentage=percentage,
    )


def get_recipe_usage(recipe: Recipe) -> list[str]:
    """
    Get names of recipes that use this recipe as a component.

    Args:
        recipe: The recipe to check usage for

    Returns:
        List of parent recipe names
    """
    return list(recipe.used_in.values_list("parent_recipe__name", flat=True))

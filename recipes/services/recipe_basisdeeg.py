"""Basisdeeg link/ontkoppel service.

link_basisdeeg: markeer een recept als wrapper van een bron-recept.
ontkoppel_basisdeeg: kopieer alle ingredienten en voorbereidingen van het
basisdeeg naar het recept als eigen rijen, verwijder de koppeling.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from django.contrib.auth.base_user import AbstractBaseUser
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.translation import gettext as _

from core.models import Tenant
from core.services.activity_log import log_activity
from recipes.constants import ComponentRole, Rekenwijze
from recipes.models import (
    Recipe,
    RecipeComposition,
)
from recipes.services.calc.rekenwijze import leg_rekenwijze_vast
from recipes.services.recipe_duplicate import (
    clone_ingredients,
    clone_preparation_steps,
    clone_recipe_base,
)


@transaction.atomic
def link_basisdeeg(
    *,
    recipe: Recipe,
    source_recipe: Recipe,
    component_percentage: Decimal | None = Decimal("100"),
    user: AbstractBaseUser | AnonymousUser | None = None,
) -> RecipeComposition:
    """Markeer `recipe` als wrapper van `source_recipe`.

    Maakt een RecipeComposition rij met role=basisdeeg. De ingredienten en
    voorbereidingen van source worden NIET gekopieerd; ze worden via FK gelezen
    op render-tijd door de calc-engine.

    `component_percentage=None` = rest-gewicht-modus (basis + verdringende extra):
    de engine leent dan de hoofddeeg-bloem en het basisdeeg neemt het restant.

    Raises:
        ValidationError: als recipe al een basisdeeg heeft, als de koppeling
            een circulaire referentie zou maken, of als recipe == source_recipe.
    """
    _validate_no_existing_basisdeeg(recipe)
    _validate_no_circular_reference(recipe, source_recipe)

    composition = RecipeComposition.objects.create(
        parent_recipe=recipe,
        child_recipe=source_recipe,
        role=ComponentRole.BASISDEEG,
        percentage=component_percentage,
        display_order=0,
    )

    log_activity(
        tenant=recipe.tenant,
        actor=user,
        action="recipe.basisdeeg.linked",
        target_type="recipe",
        target_id=recipe.id,
        target_label=recipe.name,
        changes={
            "source_recipe": {"new": source_recipe.name},
            "percentage": {"new": str(component_percentage)},
        },
    )
    leg_rekenwijze_vast(recipe)
    return composition


@dataclass(frozen=True)
class VariantResultaat:
    """Uitkomst van `convert_to_variant`: de koppeling en wat er met de eigen regels gebeurde."""

    composition: RecipeComposition
    gebleven: tuple[str, ...] = ()
    vervallen: tuple[str, ...] = ()


@transaction.atomic
def convert_to_variant(
    *,
    recipe: Recipe,
    source_recipe: Recipe,
    user: AbstractBaseUser | AnonymousUser | None = None,
) -> VariantResultaat:
    """Zet een bestaand, volledig recept in-place om naar een **variant van** `source_recipe`.

    Anders dan `link_basisdeeg` (dat alleen een koppeling toevoegt) verwijdert dit eerst het
    eigen deeg dat het basisdeeg al levert, zodat er niet dubbel geteld wordt:

    - eigen losse ingredienten die het basisdeeg al levert (zelfde ingredient ergens in de bron),
      eigen meel, en regels zonder percentage gaan weg;
    - eigen losse **extra's met een percentage** (rozijnen 25%) blijven: de rekenmotor rekent ze
      als percentage van het meel van het basisdeeg. Een regel met alleen grammen kan dat niet
      (hij zou als vast gewicht tegen de rest van de batch staan) en vervalt, met melding;
    - eigen **bloemhoudende** sub-preps (voordeeg/desem) gaan weg (de bron levert ze);
    - flour-loze extra's (de soaker/topping) blijven als eigen composities staan.

    Daarna komt er een basisdeeg-koppeling als **rest-gewicht**. Wat weggaat en blijft is
    ``basisdeeg_plan.plan_koppelen`` (de melding vooraf); de actie voert dat plan uit via
    ``pas_toe`` (tak "Koppel aan bestaand deeg") en ``schrijf_vorm``. De batch blijft.

    Raises:
        ValidationError: als recipe al een basisdeeg heeft, bij een circulaire referentie,
            recipe == source_recipe, cross-tenant bron of een bron die zelf een variant is.
    """
    from recipes.services.basisdeeg_plan import plan_koppelen
    from recipes.services.calc.pas_toe import pas_toe
    from recipes.services.calc.pas_toe.lezen import vorm_van
    from recipes.services.calc.pas_toe.vorm import Geweigerd, NieuwKoppel
    from recipes.services.calc.schrijf import schrijf_vorm

    if recipe.tenant_id != source_recipe.tenant_id:
        raise ValidationError(_("Bron-recept hoort bij een andere bakkerij."))
    _validate_no_existing_basisdeeg(recipe)
    _validate_no_circular_reference(recipe, source_recipe)
    plan = plan_koppelen(recipe, source_recipe)
    if plan.fout is not None:
        raise ValidationError(plan.fout)
    nieuw = pas_toe(
        vorm_van(recipe, rekenwijze=Rekenwijze.PCT),
        NieuwKoppel(
            kind_id=source_recipe.pk,
            rol=ComponentRole.BASISDEEG,
            eenheid="pct",
            waarde=Decimal(0),
            kind=plan.bron,
            weg=plan.weg,
        ),
    )
    if isinstance(nieuw, Geweigerd):
        raise ValidationError(nieuw.melding)
    schrijf_vorm(recipe, nieuw)
    composition = recipe.components.get(role=ComponentRole.BASISDEEG)

    log_activity(
        tenant=recipe.tenant,
        actor=user,
        action="recipe.basisdeeg.variant",
        target_type="recipe",
        target_id=recipe.id,
        target_label=recipe.name,
        changes={
            "source_recipe": {"new": source_recipe.name},
            "eigen_regels": {
                "old": ", ".join(plan.vervallen + plan.gebleven),
                "new": ", ".join(plan.gebleven),
            },
        },
    )
    return VariantResultaat(
        composition=composition, gebleven=plan.gebleven, vervallen=plan.vervallen
    )


@transaction.atomic
def ontkoppel_basisdeeg(
    *,
    recipe: Recipe,
    user: AbstractBaseUser | AnonymousUser | None = None,
) -> None:
    """Kopieer alle ingredienten en voorbereidingen van het basisdeeg naar
    `recipe` als eigen rijen. Verwijder daarna de basisdeeg-RecipeComposition.

    Bij 100%: ingredienten worden eigen rijen op het recept, voorbereidingen
    worden gedupliceerd als nieuwe Recipe objecten.
    Bij <100%: het basisdeeg wordt een compositie (role=voorbereiding) met het
    originele percentage, zodat de doorrekening identiek blijft.

    Het originele bron-recept blijft ongewijzigd. Onomkeerbaar.

    Raises:
        ValidationError: als recipe geen basisdeeg-link heeft.
    """
    basisdeeg_link = recipe.components.filter(role=ComponentRole.BASISDEEG).first()
    if basisdeeg_link is None:
        raise ValidationError(
            _("Recept '%(naam)s' heeft geen basisdeeg om te ontkoppelen.") % {"naam": recipe.name}
        )

    source = basisdeeg_link.child_recipe
    source_name = source.name
    percentage = basisdeeg_link.percentage

    if percentage is None or percentage == Decimal("100"):
        # Rest-gewicht (None) OF 100%: het basisdeeg gedraagt zich als "de bron inline"
        # (de calc-engine leent de hoofddeeg-bloem voor een rest-gewicht-wrapper), dus de
        # schone ontkoppeling is de bron-ingredienten als eigen rijen materialiseren.
        # Eventuele extra's (als % van de bloem) blijven staan en blijven meeschalen.
        offset = recipe.recipe_ingredients.count()
        clone_ingredients(source, recipe, offset=offset)
        # Dupliceer voorbereidingen recursief
        _deep_copy_compositions(from_recipe=source, to_recipe=recipe, parent_name=recipe.name)
    else:
        # Bij een expliciet <100%: dupliceer het basisdeeg als compositie met het
        # originele percentage, zodat de engine identiek doorrekent
        recipe_copy = _deep_clone_recipe(source, recipe.tenant, parent_name=recipe.name)
        RecipeComposition.objects.create(
            parent_recipe=recipe,
            child_recipe=recipe_copy,
            role=ComponentRole.VOORBEREIDING,
            percentage=percentage,
            display_order=basisdeeg_link.display_order,
        )

    # Verwijder de basisdeeg-link
    basisdeeg_link.delete()

    leg_rekenwijze_vast(recipe)
    log_activity(
        tenant=recipe.tenant,
        actor=user,
        action="recipe.basisdeeg.ontkoppeld",
        target_type="recipe",
        target_id=recipe.id,
        target_label=recipe.name,
        changes={"source_recipe": {"old": source_name}},
    )


# ---------------------------------------------------------------------------
# Validatie helpers
# ---------------------------------------------------------------------------


def _validate_no_existing_basisdeeg(recipe: Recipe) -> None:
    """Raise ValidationError als recipe al een basisdeeg-compositie heeft."""
    if recipe.components.filter(role=ComponentRole.BASISDEEG).exists():
        raise ValidationError(
            _("Recept '%(naam)s' heeft al een basisdeeg-koppeling.") % {"naam": recipe.name}
        )


def _validate_no_circular_reference(recipe: Recipe, source_recipe: Recipe) -> None:
    """Raise ValidationError als de koppeling een circulaire referentie maakt."""
    if recipe.id == source_recipe.id:
        raise ValidationError(_("Een recept kan niet aan zichzelf gekoppeld worden."))

    # Check of source_recipe (direct of indirect) al naar recipe verwijst
    visited: set[int] = set()
    to_check = [source_recipe.id]

    while to_check:
        current_id = to_check.pop()
        if current_id in visited:
            continue
        visited.add(current_id)

        child_ids = list(
            RecipeComposition.objects.filter(parent_recipe_id=current_id).values_list(
                "child_recipe_id", flat=True
            )
        )
        if recipe.id in child_ids:
            raise ValidationError(
                _(
                    "Circulaire referentie: '%(bron)s' verwijst al "
                    "(direct of indirect) naar '%(recept)s'."
                )
                % {"bron": source_recipe.name, "recept": recipe.name}
            )
        to_check.extend(child_ids)


# ---------------------------------------------------------------------------
# Kopieer helpers
# ---------------------------------------------------------------------------


def _deep_copy_compositions(
    *,
    from_recipe: Recipe,
    to_recipe: Recipe,
    parent_name: str = "",
) -> None:
    """Dupliceer voorbereidingen en afwerkingen van from_recipe naar to_recipe.

    Elke child_recipe wordt gedupliceerd als nieuw Recipe object met eigen
    RecipeIngredient, RecipeComposition en PreparationStep rijen (recursief).
    """
    max_order = to_recipe.components.count()
    for i, comp in enumerate(from_recipe.components.order_by("display_order")):
        recipe_copy = _deep_clone_recipe(
            comp.child_recipe,
            to_recipe.tenant,
            parent_name=parent_name or to_recipe.name,
        )
        RecipeComposition.objects.create(
            parent_recipe=to_recipe,
            child_recipe=recipe_copy,
            role=comp.role,
            percentage=comp.percentage,
            amount_grams=comp.amount_grams,
            is_main_dough_ingredient=comp.is_main_dough_ingredient,
            display_order=max_order + i,
        )


def _deep_clone_recipe(
    source: Recipe,
    tenant: Tenant,
    parent_name: str = "",
) -> Recipe:
    """Maak een volledige kopie van een recipe (ingredienten, composities, stappen).

    Naam wordt "{parent_name} - {source_name}" om uniek te zijn en
    herkenbaar voor de bakker. Gebruikt de gedeelde clone-helpers uit
    recipe_duplicate zodat alle velden meegekopieerd worden.
    """
    name = f"{parent_name} - {source.name}" if parent_name else f"Kopie van {source.name}"
    base_name = name
    counter = 2
    while Recipe.objects.filter(tenant=tenant, name=name).exists():
        name = f"{base_name} ({counter})"
        counter += 1

    copy = clone_recipe_base(source, tenant, name)
    clone_ingredients(source, copy)
    clone_preparation_steps(source, copy)
    _deep_copy_compositions(from_recipe=source, to_recipe=copy)
    leg_rekenwijze_vast(copy)
    return copy

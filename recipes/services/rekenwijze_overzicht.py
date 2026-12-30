"""Overzicht en herstel van de rekenwijze per bakkerij (ADR-0027).

`overzicht` telt per bakkerij hoeveel recepten welke rekenwijze hebben en noemt de recepten
zonder (niet eenduidig) met de reden. `herstelvoorstel` laat voor één recept zien wat opnieuw
opslaan doet: de opslag vult ontbrekende percentages uit de grammen, waardoor een deeg
eenduidig kan worden, maar ook wat productie afweegt kan veranderen. `herstel` voert dat uit.
Niets hiervan draait vanzelf: herstel is altijd een keuze per recept.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from django.core.exceptions import ValidationError
from django.db import transaction

from recipes.models import Recipe, RecipeComposition
from recipes.services.calc.rekenwijze import afgeleide_rekenwijze, leg_rekenwijze_vast
from recipes.services.recipe_create import ComponentInput, IngredientInput
from recipes.services.recipe_structure_update import update_recipe_structure
from recipes.services.rekencontrole import Verschil, _meet_recept, _vergelijk_recept
from recipes.services.sync_detection import check_stale_products, create_stale_alerts

if TYPE_CHECKING:
    from core.models import Tenant


@dataclass(frozen=True)
class ZonderRekenwijze:
    """Een recept waarvan het deeg niet eenduidig is."""

    recept_id: int
    naam: str
    actief: bool
    reden: str


@dataclass(frozen=True)
class Overzicht:
    """De stand van de rekenwijze bij één bakkerij."""

    tenant: str
    pct: int = 0
    gram: int = 0
    zonder: tuple[ZonderRekenwijze, ...] = ()
    verouderd: tuple[str, ...] = ()


@dataclass(frozen=True)
class Voorstel:
    """Wat opnieuw opslaan met één recept doet."""

    recept_id: int
    naam: str
    reden_voor: str
    rekenwijze_na: str
    reden_na: str
    verschillen: list[Verschil] = field(default_factory=list)
    # Gevuld als het recept niet opnieuw op te slaan is (bijvoorbeeld meel telt niet op tot 100).
    fout: str = ""

    @property
    def lost_op(self) -> bool:
        return bool(self.rekenwijze_na)


def overzicht(tenant: Tenant) -> Overzicht:
    """Tel de rekenwijzen van *tenant* en noem wat leeg is of niet meer bij de rijen past."""
    pct = gram = 0
    zonder: list[ZonderRekenwijze] = []
    verouderd: list[str] = []
    for recept in Recipe.objects.filter(tenant=tenant).order_by("name"):
        uitkomst = afgeleide_rekenwijze(recept)
        if recept.rekenwijze != uitkomst.recept:
            verouderd.append(recept.name)
        if not uitkomst.eenduidig:
            zonder.append(
                ZonderRekenwijze(recept.pk, recept.name, recept.is_active, uitkomst.reden)
            )
        elif uitkomst.recept == "pct":
            pct += 1
        else:
            gram += 1
    return Overzicht(
        tenant=tenant.slug, pct=pct, gram=gram, zonder=tuple(zonder), verouderd=tuple(verouderd)
    )


def werk_bij(tenant: Tenant) -> int:
    """Leg voor elk recept van *tenant* de rekenwijze opnieuw vast; geeft het aantal recepten.

    Verandert geen regel of koppeling en dus geen gram: alleen het veld volgt de rijen.
    """
    aantal = 0
    for recept in Recipe.objects.filter(tenant=tenant):
        leg_rekenwijze_vast(recept)
        aantal += 1
    return aantal


def _opgeslagen_stand(recept: Recipe) -> dict[str, Any]:
    regels = [
        IngredientInput(
            ingredient_name=ri.ingredient.name,
            percentage=ri.percentage,
            amount_grams=ri.amount_grams,
            input_mode=ri.input_mode,
            is_flour=ri.is_flour,
            is_weekwater=ri.is_weekwater,
            display_order=ri.display_order,
        )
        for ri in recept.recipe_ingredients.select_related("ingredient").order_by(
            "display_order", "pk"
        )
    ]
    koppels = [
        ComponentInput(
            child_recipe_id=c.child_recipe_id,
            role=c.role,
            is_main_dough_ingredient=c.is_main_dough_ingredient,
            display_order=c.display_order,
            amount_grams=c.amount_grams,
            percentage=c.percentage,
        )
        for c in RecipeComposition.objects.filter(parent_recipe=recept).order_by(
            "display_order", "pk"
        )
    ]
    return {"ingredient_inputs": regels, "component_inputs": koppels}


def _sla_opnieuw_op(recept: Recipe, actor: Any) -> None:
    update_recipe_structure(
        recipe=recept,
        tenant=recept.tenant,
        name=recept.name,
        notes=recept.notes,
        input_mode=recept.input_mode,
        prep_time_hours=recept.prep_time_hours,
        category_id=recept.category_id,
        loaded_updated_at=recept.updated_at,
        actor=actor,
        ook_ongewijzigd=True,
        **_opgeslagen_stand(recept),
    )


def _voorstel(recept: Recipe, actor: Any) -> Voorstel:
    voor = afgeleide_rekenwijze(recept)
    meting_voor = _meet_recept(recept, zonder_batch=True)
    _sla_opnieuw_op(recept, actor)
    recept.refresh_from_db()
    na = afgeleide_rekenwijze(recept)
    meting_na = _meet_recept(recept, zonder_batch=True)
    return Voorstel(
        recept_id=recept.pk,
        naam=recept.name,
        reden_voor=voor.reden,
        rekenwijze_na=na.recept,
        reden_na=na.reden,
        verschillen=_vergelijk_recept(meting_voor, meting_na),
    )


def herstelvoorstel(recept: Recipe) -> Voorstel:
    """Wat opnieuw opslaan zou doen, zonder iets te bewaren.

    Is het recept niet opnieuw op te slaan, dan staat de reden in `fout`; de droogloop gaat
    dan door met het volgende recept.
    """
    try:
        with transaction.atomic():
            voorstel = _voorstel(recept, None)
            transaction.set_rollback(True)
    except (ValidationError, ValueError, ArithmeticError) as exc:
        reden = afgeleide_rekenwijze(recept).reden
        return Voorstel(recept.pk, recept.name, reden, "", reden, fout=_fouttekst(exc))
    recept.refresh_from_db()
    return voorstel


def _fouttekst(exc: Exception) -> str:
    berichten = getattr(exc, "messages", None)
    return str(berichten[0]) if berichten else str(exc)


def herstel(recept: Recipe, actor: Any = None) -> Voorstel:
    """Sla het recept opnieuw op (ontbrekende percentages worden ingevuld) en meld het gevolg.

    Net als de schermopslag: gekoppelde producten die daardoor achterlopen krijgen een melding.
    """
    with transaction.atomic():
        voorstel = _voorstel(recept, actor)
    stale = check_stale_products(recept)
    if stale:
        create_stale_alerts(recept, stale, recept.tenant)
    return voorstel

"""``Recipe.batch_g`` vullen met de batch van de opgeslagen getallen (COMMIT_R3, ADR-0028).

Gebruikt door de datamigratie ``0051_batch_g_vullen``, het commando ``recept_rekenweg vul``, de
oude schrijfweg van een deeg dat niet eenduidig is (tot R7c) en, voor een recept waarvan
``batch_g`` nog leeg is, ``bereken(recept, Standaardbatch())``.

Tot R5 rekende het receptscherm zelf zo (``getypt_blijft``): de batch waarin de opgeslagen
grammen van de eigen regels en de opgeslagen koppelgewichten precies terugkomen; zonder
opgeslagen gewicht aantal x stuksgewicht x verlies; zonder enig gewicht geen batch. Sinds R5
rekent het scherm op ``batch_g`` (``calc/bereken.py``); deze module legt alleen die batch vast.
Eigenaar van wat hier nog rekent: R7c (de omzetting per vorm maakt de oude schrijfweg overbodig).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING, Any

from core.services.activity_log import log_activity

if TYPE_CHECKING:
    from core.models import Tenant
    from recipes.models import Recipe
    from recipes.services.calc.stand import Bron
    from recipes.services.calc.types import RecipePayload
    from recipes.services.recipe_calc import CalculationResult

_Q01 = Decimal("0.01")
# Een recept zonder stuksgewicht rekent de motor door op dit interne anker; zonder opgeslagen
# gewicht krijgt zo'n recept geen batch, dus niemand ziet dit getal.
_ANKER = Decimal("1000")
# Hoe dicht de som van de motor bij de opgeslagen som moet komen (grammen hebben twee decimalen).
_RAAK = Decimal("0.005")
_RONDES = 4


def opgeslagen_eigen_grammen(recipe: Recipe) -> dict[int, Decimal]:
    """Regel-id -> getypte gram, voor de eigen regels van *recipe* die niet op procent staan."""
    # audit: geen gebruikersactie - alleen lezen
    from recipes.models import RecipeIngredient

    return {
        pk: gram
        for pk, gram in RecipeIngredient.objects.filter(recipe=recipe)
        .exclude(input_mode="pct")
        .values_list("pk", "amount_grams")
        if gram is not None and gram > 0
    }


def opgeslagen_koppelgewichten(recipe: Recipe) -> dict[int, Decimal]:
    """Subrecept-id -> het gewicht dat in *recipe* staat, voor koppels met een gewicht."""
    # audit: geen gebruikersactie - alleen lezen
    from recipes.models import RecipeComposition

    return {
        kind: gram
        for kind, gram in RecipeComposition.objects.filter(parent_recipe=recipe).values_list(
            "child_recipe_id", "amount_grams"
        )
        if gram is not None and gram > 0
    }


def heeft_gewicht(recipe: Recipe, bron: Bron | None = None) -> bool:
    """Is er een batch te rekenen: per batch, een stuksgewicht, of een opgeslagen gewicht?"""
    if recipe.batch_invoer or recipe.final_weight:
        return True
    if bron is not None:
        return any(bron.opgeslagen(recipe))
    return bool(opgeslagen_eigen_grammen(recipe) or opgeslagen_koppelgewichten(recipe))


def motor_koppelgewichten(uitkomst: CalculationResult, recipe_id: int) -> dict[int, Decimal]:
    """Subrecept-id -> het gewicht van zijn hele tak direct onder *recipe_id* in de uitkomst."""
    from recipes.services.recept_versie_grammen import _onderdeel_totalen

    totalen = _onderdeel_totalen(list(uitkomst.components))
    return {
        comp.recipe_id: totalen.get(comp.recipe_id, Decimal("0"))
        for comp in uitkomst.components
        if comp.parent_recipe_id == recipe_id and comp.depth == 1
    }


def _som_gedeeld(
    opgeslagen: dict[int, Decimal], motor: dict[int, Decimal]
) -> tuple[Decimal, Decimal]:
    gedeeld = [k for k in opgeslagen if k in motor]
    return (
        sum((opgeslagen[k] for k in gedeeld), Decimal("0")),
        sum((motor[k] for k in gedeeld), Decimal("0")),
    )


def _som_motor(
    uitkomst: CalculationResult, recipe_id: int, eigen: dict[int, Decimal], kop: dict[int, Decimal]
) -> tuple[Decimal, Decimal]:
    """(som opgeslagen, som motor) over de eigen regels en koppels die in beide voorkomen."""
    eigen_motor = {
        ing.regel_id: ing.grams
        for comp in uitkomst.components
        if comp.recipe_id == recipe_id and not comp.parent_recipe_id
        for ing in comp.ingredients
        if ing.regel_id is not None
    }
    e_op, e_mo = _som_gedeeld(eigen, eigen_motor)
    k_op, k_mo = _som_gedeeld(kop, motor_koppelgewichten(uitkomst, recipe_id))
    return e_op + k_op, e_mo + k_mo


def _zonder_herschalen(
    recipe: Recipe,
    reken: Callable[[Decimal | None], CalculationResult],
    eigen: dict[int, Decimal],
    kop: dict[int, Decimal],
) -> CalculationResult:
    """De batch waarin de opgeslagen getallen terugkomen: de motor is affien in het doel, dus een
    secant vindt het doel waarop de som van de opgeslagen regels en koppels terugkomt."""
    uitkomst = reken(None)
    doel_a = uitkomst.total_dough_weight
    som_op, som_a = _som_motor(uitkomst, recipe.pk, eigen, kop)
    if som_op <= 0 or som_a <= 0 or abs(som_a - som_op) < _RAAK or doel_a <= 0:
        return uitkomst
    doel_b = doel_a * som_op / som_a
    beste = uitkomst
    for _ in range(_RONDES):
        kandidaat = reken(doel_b)
        _, som_b = _som_motor(kandidaat, recipe.pk, eigen, kop)
        beste = kandidaat
        if abs(som_b - som_op) < _RAAK or som_b == som_a:
            break
        doel_a, som_a, doel_b = (
            doel_b,
            som_b,
            doel_b + (som_op - som_b) * (doel_b - doel_a) / (som_b - som_a),
        )
        if doel_b <= 0:
            break
    return beste


def opgeslagen_uitkomst(recipe: Recipe) -> CalculationResult:
    """Het recept doorgerekend op de batch van zijn opgeslagen getallen (het scherm tot R5).

    Raises:
        ValueError: bij een kringverwijzing of een recept dat niet door te rekenen is.
    """
    return _opgeslagen(recipe)[0]


def _getallen(recipe: Recipe, bron: Bron | None) -> tuple[dict[int, Decimal], dict[int, Decimal]]:
    """De opgeslagen getypte grammen en koppelgewichten: uit de tabellen, of (R14b) uit de rijen
    van een stand in het geheugen (zelfde regel, ``Bron.opgeslagen``)."""
    if bron is None:
        return opgeslagen_eigen_grammen(recipe), opgeslagen_koppelgewichten(recipe)
    return bron.opgeslagen(recipe)


def _opgeslagen(
    recipe: Recipe, bron: Bron | None = None
) -> tuple[CalculationResult, RecipePayload]:
    from recipes.services.calc.integrations import compute_full_result
    from recipes.services.calc.payload_io import build_payload_from_recipe
    from recipes.services.recipe_calc import _to_legacy_result, resolve_recipe_loss

    productieverlies, bakverlies = resolve_recipe_loss(recipe)
    stuk = Decimal(recipe.final_weight) if recipe.final_weight else _ANKER
    # De receptboom één keer uit de database; elke ronde vervangt alleen het doel.
    basis = build_payload_from_recipe(
        recipe, recipe.default_quantity or 1, stuk, productieverlies, bakverlies, standen=bron
    )
    basis = replace(basis, piece_weight=_exact_stuk(recipe, basis, productieverlies, bakverlies))

    def reken(doel: Decimal | None) -> CalculationResult:
        payload = basis if doel is None else replace(basis, doel_deeg=doel)
        return _to_legacy_result(compute_full_result(payload), payload)

    eigen, kop = _getallen(recipe, bron)
    if eigen or kop or not _brug(recipe):
        return _zonder_herschalen(recipe, reken, eigen, kop), basis
    # Brug van R6e: zonder opgeslagen gewicht en met een stuk rekent het recept op ``batch_g``.
    doel = Decimal(recipe.batch_g or 0)
    gewoon = reken(None)
    som = sum((i.grams for c in gewoon.components for i in c.ingredients), Decimal(0))
    return (gewoon if abs(som - doel) <= _Q01 else reken(doel)), basis


def _exact_stuk(
    recipe: Recipe, basis: RecipePayload, productieverlies: Decimal, bakverlies: Decimal
) -> Decimal:
    """Exact stuksgewicht van een batchrecept, of ongewijzigd het stuk van *basis*.

    Tot R16f deed ``payload_io`` dit voor elke aanroeper (PLAN_RECEPT_VERSIES COMMIT_A2); sinds
    R16f rekent de rekenkern op de batch en leest alleen deze vulling (eigenaar R7c) het
    opgeslagen stuksgewicht nog. Alleen als dat getal de afronding is van batch-grammen /
    verliesfactor / aantal; anders (verouderd getal, ontbrekende grammen) blijft het staan.
    """
    from recipes.services.calc.verlies import verliesfactor

    stuk = basis.piece_weight
    opbrengst = recipe.default_quantity or 0
    if not recipe.batch_invoer or recipe.final_weight is None or stuk != recipe.final_weight:
        return stuk
    if opbrengst < 1 or any(c.amount_grams is None for c in basis.components):
        return stuk
    grammen = sum((i.amount_grams or Decimal(0) for i in basis.ingredients), Decimal(0))
    grammen += sum((c.amount_grams or Decimal(0) for c in basis.components), Decimal(0))
    if grammen <= 0:
        return stuk
    exact = (grammen / verliesfactor(productieverlies, bakverlies) / opbrengst).quantize(
        Decimal("0.000001")
    )
    return exact if exact.quantize(_Q01, rounding=ROUND_HALF_UP) == recipe.final_weight else stuk


def _brug(recipe: Recipe) -> bool:
    return bool(recipe.batch_g and recipe.batch_g > 0 and recipe.final_weight)


def batch_van_het_scherm(recept: Recipe, bron: Bron | None = None) -> Decimal | None:
    """De som van de opgeslagen batch (``opgeslagen_uitkomst``) op 0,01 g; leeg zonder gewicht.

    Een recept zonder enig gewicht (alleen procenten, geen stuksgewicht) heeft geen batch. Een
    subrecept onder een koppel zonder hoeveelheid telt niet mee (``bereken.batch_som``, zoals
    ``pas_toe``): de motor weegt het los bovenop de batch.

    ``bron`` (R14b): dezelfde regel op rijen in het geheugen (een snapshot zonder batch), niet op
    de tabellen.

    Raises:
        ValueError: het recept is niet door te rekenen (kringverwijzing).
    """
    from recipes.services.calc.bereken import batch_som, lege_koppels

    if not heeft_gewicht(recept, bron):
        return None
    uitkomst, payload = _opgeslagen(recept, bron)
    som = batch_som(uitkomst, lege_koppels(payload))
    if som <= 0:
        return None
    return som.quantize(_Q01, rounding=ROUND_HALF_UP)


def ververs_batch_g(recept: Recipe) -> None:
    """Na de oude schrijfweg (tot R7c): ``batch_g`` opnieuw uit de opgeslagen getallen, zodat het
    scherm (dat op ``batch_g`` rekent) toont wat er net is opgeslagen."""
    if recept.batch_g is None:
        return
    nieuw = batch_van_het_scherm(recept)
    if nieuw != recept.batch_g:
        type(recept).objects.filter(pk=recept.pk).update(batch_g=nieuw)
        recept.batch_g = nieuw


def vul_batch_g(recept: Recipe, *, alleen_afwijkend: bool = False) -> bool:
    """Zet ``batch_g`` als het leeg is, of (met *alleen_afwijkend*) als het afwijkt van het scherm.

    Returns:
        True als ``batch_g`` veranderde.
    """
    if recept.batch_g is not None and not alleen_afwijkend:
        return False
    nieuw = batch_van_het_scherm(recept)
    if nieuw == recept.batch_g:
        return False
    type(recept).objects.filter(pk=recept.pk).update(batch_g=nieuw)
    recept.batch_g = nieuw
    return True


def vul_bakkerij(tenant: Tenant, *, alleen_afwijkend: bool = False, actor: Any = None) -> list[int]:
    """``vul_batch_g`` voor elk recept van *tenant*, met ``log_activity`` per gewijzigd recept.

    Returns:
        De ids van de gewijzigde recepten.
    """
    from recipes.models import Recipe

    gewijzigd: list[int] = []
    for recept in Recipe.objects.for_tenant(tenant).select_related("tenant").order_by("pk"):
        oud = recept.batch_g
        if vul_batch_g(recept, alleen_afwijkend=alleen_afwijkend):
            gewijzigd.append(recept.pk)
            log_activity(
                tenant=tenant,
                actor=actor,
                action="recipe_batch_g_filled",
                target_type="recipe",
                target_id=recept.pk,
                target_label=recept.name[:200],
                changes={"batch_g": [str(oud), str(recept.batch_g)]},
            )
    return gewijzigd

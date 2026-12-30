"""Centrale calc-adapter voor gewone en volledige-batchberekeningen."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import TYPE_CHECKING, Protocol

from django.core.exceptions import ValidationError

from core.logging import get_logger
from production.dataclasses import ProductData, ProductionContext, ProductionWarning
from production.services.batch_planning import BatchPlan
from products.models import Product
from recipes.models import Recipe
from recipes.models_versie import RecipeVersion, RecipeVersionStatus
from recipes.services.calc.bereken import (
    Weigering,
    bereken_product,
    mislukt,
    recept_van,
    stuks_over_dagen,
)
from recipes.services.recept_versie_dag import (
    Versiestand,
    geplande_versies_voor,
    met_versiegetallen,
    reken_met_versies,
)
from recipes.services.recipe_calc import CalculationResult, calculate

if TYPE_CHECKING:
    from recipes.services.calc.stand import Bron

logger = get_logger(__name__)


class RecipeCalculator(Protocol):
    def __call__(
        self,
        *,
        recipe: Recipe,
        quantity: int,
        stuksgewicht: Decimal,
        production_loss: Decimal,
        bake_loss: Decimal,
    ) -> CalculationResult: ...


@dataclass(frozen=True)
class ProductCalculationBundle:
    """Gedeelde calc-resultaten met optionele batchplannen per product."""

    results: dict[int, CalculationResult]
    batch_plans: dict[int, BatchPlan]
    # Gewicht per stuk uit een geplande receptversie, alleen waar het afwijkt van het live
    # productgewicht in de ``ProductionContext`` (de kaart toont dan het gewicht waarmee gerekend is).
    gewichten: dict[int, int] = field(default_factory=dict)


_effective_recipe = recept_van


def _requested_product_ids(production_ctx: ProductionContext) -> list[int]:
    return [
        product.product_id
        for category in production_ctx.categories
        for product in category.products
        if product.has_recipe and product.grand_total.total > 0
    ]


def _warn(production_ctx: ProductionContext, product_name: str, message: str) -> None:
    production_ctx.warnings.append(ProductionWarning(product_name=product_name, message=message))


def _calculate_product(
    production_ctx: ProductionContext,
    product: ProductData,
    db_product: Product,
    complete_batches: bool,
    calculator: RecipeCalculator,
    gewicht: int | None,
    bron: Bron | None = None,
) -> tuple[CalculationResult, BatchPlan | None] | None:
    """Vraag het werkvel van één product aan ``bereken_product`` (ADR-0028); de keuze per stuk of
    hele batches staat daar. Een weigering komt als waarschuwing op de context."""
    recipe = recept_van(db_product)
    if recipe is None:
        return None
    # Meer dagen in hele batches: elke dag zijn eigen hele batches, zoals het werkvel per dag.
    per_dag = [d.total for d in product.per_day.values()] or [product.grand_total.total]
    try:
        stuks = stuks_over_dagen(db_product, per_dag, hele_batches=complete_batches, standen=bron)
        uitkomst = bereken_product(
            db_product,
            stuks,
            hele_batches=complete_batches,
            gewicht=gewicht,
            rekenaar=calculator,
            standen=bron,
        )
    except ValidationError:
        # Product en recept van verschillende bakkerijen (ADR-0008): niet rekenen.
        uitkomst = Weigering(mislukt(recipe))
    if uitkomst is None:
        return None
    if isinstance(uitkomst, Weigering):
        _warn(production_ctx, product.product_name, uitkomst.bericht)
        return None
    result, batch_plan = uitkomst
    if not any(component.ingredients for component in result.components):
        logger.info(
            "recipe_no_ingredients",
            recipe_name=recipe.name,
            product_name=product.product_name,
        )
        return None
    return result, batch_plan


def build_product_calculation_bundle(
    production_ctx: ProductionContext,
    *,
    complete_batches: bool = False,
    _calculator: RecipeCalculator | None = None,
) -> ProductCalculationBundle:
    """Bereken elk gevraagd receptproduct eenmaal, optioneel in hele batches.

    De product-ID's komen uit de tenant-gescopte ``ProductionContext``. In de
    batchmodus plant elk product en elke variant onder een recept per batch hele
    batches met zijn eigen aantal (``Product.stuks_per_batch``, leeg = het aantal
    van het recept); een productgewicht is dan niet nodig. Een recept per stuk, en
    een batchrecept als genest onderdeel, houdt het exacte productgewicht-pad.

    Receptversies (ADR-0023): geldt voor alle dagen een geplande versie (ingangsdatum op of vóór
    de eerste dag), dan rekent de bereiding met die versie. Valt een ingangsdatum midden in de
    dagen, dan rekent hij met de huidige versie en staat er een waarschuwing bij.
    """
    product_ids = _requested_product_ids(production_ctx)
    if not product_ids:
        return ProductCalculationBundle(results={}, batch_plans={})
    product_map = _product_map(product_ids)
    toepassen = _versies_van_de_dagen(production_ctx, product_map)
    production_ctx.receptversies = _versienummers(product_map, toepassen)
    if not toepassen:
        return _bouw_bundel(production_ctx, product_map, complete_batches, _calculator)

    def bij_fout(versies: list[RecipeVersion]) -> None:
        for versie in versies:
            _meld_versiewissel(production_ctx, versie, "fout")
        # Er wordt nu met de huidige versies gerekend; de kaart moet die nummers noemen.
        production_ctx.receptversies = _versienummers(product_map, [])

    def bundel(stand: Versiestand | None) -> ProductCalculationBundle:
        # Op de oude weg (een deeg dat niet eenduidig is, tot R7c) staan de versies binnen de
        # teruggedraaide transactie in de tabellen: daar de producten vers ophalen.
        producten = _product_map(product_ids) if stand and stand.teruggedraaid else product_map
        return _bouw_bundel(production_ctx, producten, complete_batches, _calculator, stand)

    # Zonder te schrijven (R14c): de versies gaan als stand mee. Mislukt dat, dan rekent het met
    # de huidige versies (``bij_fout`` meldt het).
    return reken_met_versies(toepassen, bundel, bij_fout)


def _meld_versiewissel(
    production_ctx: ProductionContext, versie: RecipeVersion, reden: str
) -> None:
    """Noteer een recept waarvoor deze bereiding niet met de geplande versie rekent."""
    production_ctx.versiewissels.append(
        {
            "recept": versie.recipe.name,
            "datum": versie.ingangsdatum.strftime("%d-%m-%Y") if versie.ingangsdatum else "",
            "reden": reden,
        }
    )


def _versienummers(
    product_map: dict[int, Product], toepassen: list[RecipeVersion]
) -> dict[int, int]:
    """Per product het nummer van de receptversie waarmee deze bereiding rekent (B12).

    De geplande versie als die voor alle dagen geldt, anders de versie in gebruik. Een recept
    zonder versies (schakelaar uit, of nog nooit opgeslagen sinds hij aan staat) krijgt niets.
    """
    recepten = {pid: _effective_recipe(p) for pid, p in product_map.items()}
    recepten_met_id = {pid: r for pid, r in recepten.items() if r is not None}
    if not recepten_met_id:
        return {}
    tenant = next(iter(recepten_met_id.values())).tenant
    if not getattr(tenant, "receptversies_aan", False):
        return {}
    nummers: dict[int, int] = dict(
        RecipeVersion.objects.for_tenant(tenant)
        .filter(
            recipe_id__in={r.pk for r in recepten_met_id.values()},
            status=RecipeVersionStatus.IN_GEBRUIK,
        )
        .order_by("nummer")
        .values_list("recipe_id", "nummer")
    )
    nummers.update({v.recipe_id: v.nummer for v in toepassen})
    return {pid: nummers[r.pk] for pid, r in recepten_met_id.items() if r.pk in nummers}


def _product_map(product_ids: list[int]) -> dict[int, Product]:
    return {
        product.id: product
        # tenant-unscoped: ids uit tenant-scoped ProductionContext
        for product in Product.objects.filter(id__in=product_ids).select_related(
            "recipe", "recipe__tenant", "parent__recipe", "parent__recipe__tenant"
        )
    }


def _versies_van_de_dagen(
    production_ctx: ProductionContext, product_map: dict[int, Product]
) -> list[RecipeVersion]:
    recepten = [r for r in (_effective_recipe(p) for p in product_map.values()) if r is not None]
    if not recepten:
        return []
    toepassen, niet_toegepast = geplande_versies_voor(
        recepten[0].tenant, {r.pk for r in recepten}, production_ctx.days
    )
    for versie in niet_toegepast:
        botst = bool(versie.ingangsdatum and versie.ingangsdatum <= min(production_ctx.days))
        _meld_versiewissel(production_ctx, versie, "botsing" if botst else "midden")
    return toepassen


def _eigen_apart(
    result: CalculationResult,
    hoofd: Recipe,
    eigen: dict[int, str],
    sleutels: dict[tuple[int, int], int],
) -> CalculationResult:
    """Een subrecept met bereik "eigen" rekent onder zijn echte id, maar is in de bereiding een
    ander deeg dan hetzelfde subrecept onder andere recepten (herstel maakte er een kopie van).
    Het krijgt daarom een eigen sleutel (negatief, nooit een echt recept) en de naam van die
    kopie, zodat de bereiding het niet samen optelt (R14c)."""
    nieuw = []
    verplaatst: dict[int, tuple[int, int]] = {}
    for comp in result.components:
        if comp.recipe_id in eigen and comp.parent_recipe_id == hoofd.pk:
            sleutel = sleutels.setdefault((hoofd.pk, comp.recipe_id), -(len(sleutels) + 1))
            verplaatst[comp.recipe_id] = (sleutel, comp.depth)
            comp = replace(comp, recipe_id=sleutel, recipe_name=eigen[comp.recipe_id])
        nieuw.append(comp)
    if not verplaatst:
        return result
    for i, comp in enumerate(nieuw):
        bij = verplaatst.get(comp.parent_recipe_id) if comp.parent_recipe_id else None
        if bij is not None and comp.depth == bij[1] + 1:
            nieuw[i] = replace(comp, parent_recipe_id=bij[0])
    return replace(result, components=nieuw)


def _bouw_bundel(
    production_ctx: ProductionContext,
    product_map: dict[int, Product],
    complete_batches: bool,
    _calculator: RecipeCalculator | None,
    stand: Versiestand | None = None,
) -> ProductCalculationBundle:
    """Reken elk gevraagd product door.

    ``stand``: de geplande versies (``reken_met_versies``). Het gewicht per stuk komt dan uit de
    versie (de productgetallen van de snapshot, of op de oude weg de vers opgehaalde rij), niet
    uit de ``ProductionContext`` (die kent alleen het live gewicht). Stuks en gewicht komen zo uit
    dezelfde versie (koude blik 6 dec 2026, middel 2).
    """
    calculator = _calculator or calculate
    results: dict[int, CalculationResult] = {}
    batch_plans: dict[int, BatchPlan] = {}
    gewichten: dict[int, int] = {}
    bron = _bron_van(product_map, stand)
    sleutels: dict[tuple[int, int], int] = {}
    for category in production_ctx.categories:
        for product in category.products:
            if not product.has_recipe or product.grand_total.total <= 0:
                continue
            db_product = product_map.get(product.product_id)
            if db_product is None:
                continue
            if stand is not None:
                db_product = met_versiegetallen(db_product, stand)
            gewicht = db_product.weight_grams if stand is not None else product.weight_grams
            calculated = _calculate_product(
                production_ctx, product, db_product, complete_batches, calculator, gewicht, bron
            )
            if calculated is None:
                continue
            result, batch_plan = calculated
            hoofd = recept_van(db_product)
            if stand is not None and hoofd is not None and hoofd.pk in stand.eigen:
                result = _eigen_apart(result, hoofd, stand.eigen[hoofd.pk], sleutels)
            results[product.product_id] = result
            if gewicht is not None and gewicht != product.weight_grams:
                gewichten[product.product_id] = gewicht
            if batch_plan is not None:
                batch_plans[product.product_id] = batch_plan

    return ProductCalculationBundle(results=results, batch_plans=batch_plans, gewichten=gewichten)


def _bron_van(product_map: dict[int, Product], stand: Versiestand | None) -> Bron | None:
    """De standen eenmaal opgelost voor alle producten (één query voor ingrediënten en één voor
    recepten). Geen standen, of de oude weg: de tabellen."""
    if stand is None or not stand.standen:
        return None
    from recipes.services.calc.stand import Bron

    recept = next((r for r in map(recept_van, product_map.values()) if r is not None), None)
    return Bron.uit(recept.tenant_id, stand.standen) if recept is not None else None

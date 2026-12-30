"""Indexen over al berekende receptcomponenten; geen database of herberekening."""

from dataclasses import dataclass
from decimal import Decimal

from recipes.constants import ComponentRole
from recipes.services.recipe_calc import CalculationResult, ComponentResult


@dataclass(frozen=True)
class PreparationIndex:
    recipe_index: dict[int, list[tuple[int, ComponentResult]]]
    product_comp_map: list[dict[int, ComponentResult]]
    subtree_totals: list[dict[int, Decimal]]
    parent_children: dict[int, list[int]]
    parent_nonbasisdeeg_children: dict[int, list[int]]
    section_order: list[int]


def _index_recipes(
    results: list[CalculationResult],
) -> dict[int, list[tuple[int, ComponentResult]]]:
    index: dict[int, list[tuple[int, ComponentResult]]] = {}
    for prod_idx, result in enumerate(results):
        for comp in result.components:
            index.setdefault(comp.recipe_id, []).append((prod_idx, comp))
    return index


def _subtree_totals(result: CalculationResult) -> dict[int, Decimal]:
    totals: dict[int, Decimal] = {}
    for comp in sorted(result.components, key=lambda c: c.depth, reverse=True):
        own = sum((ing.grams for ing in comp.ingredients), Decimal("0"))
        children_sum = sum(
            (
                totals[c.recipe_id]
                for c in result.components
                if c.parent_recipe_id == comp.recipe_id
            ),
            Decimal("0"),
        )
        totals[comp.recipe_id] = own + children_sum
    return totals


def _index_children(
    results: list[CalculationResult],
) -> tuple[dict[int, list[int]], dict[int, list[int]]]:
    parent_children: dict[int, list[int]] = {}
    parent_nonbasisdeeg_children: dict[int, list[int]] = {}
    seen_child_pairs: set[tuple[int, int]] = set()
    for result in results:
        for comp in result.components:
            if comp.parent_recipe_id is not None:
                pair = (comp.parent_recipe_id, comp.recipe_id)
                if pair not in seen_child_pairs:
                    seen_child_pairs.add(pair)
                    parent_children.setdefault(comp.parent_recipe_id, []).append(comp.recipe_id)
                    if comp.role != ComponentRole.BASISDEEG:
                        parent_nonbasisdeeg_children.setdefault(comp.parent_recipe_id, []).append(
                            comp.recipe_id
                        )
    return parent_children, parent_nonbasisdeeg_children


def build_preparation_index(results: list[CalculationResult]) -> PreparationIndex:
    """Behoud productvolgorde, eerste receptvolgorde en laatste component per kolom.

    Kindparen worden bij hun eerste verschijning ingedeeld. Basisdeeg-kinderen
    blijven buiten de aparte wrapperselectie voor family_grouping.
    """
    recipe_index = _index_recipes(results)
    parent_children, parent_nonbasisdeeg_children = _index_children(results)
    return PreparationIndex(
        recipe_index=recipe_index,
        product_comp_map=[{comp.recipe_id: comp for comp in r.components} for r in results],
        subtree_totals=[_subtree_totals(result) for result in results],
        parent_children=parent_children,
        parent_nonbasisdeeg_children=parent_nonbasisdeeg_children,
        section_order=list(recipe_index),
    )

"""Het indexcontract behoudt Decimal-totalen, inputidentiteit en eerste-kindvolgorde."""

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from production.services.preparation_index import build_preparation_index
from recipes.services.recipe_calc import CalculationResult, ComponentResult, IngredientResult


def component(
    rid: int,
    parent: int | None = None,
    depth: int = 0,
    role: str | None = None,
    grams: str = "0",
) -> ComponentResult:
    return ComponentResult(
        f"Recept {rid}",
        rid,
        role,
        None,
        [IngredientResult("Bloem", 1, None, Decimal(grams), True)],
        parent_recipe_id=parent,
        depth=depth,
    )


def result(*components: ComponentResult) -> CalculationResult:
    return CalculationResult(
        recipe_name="Recept",
        quantity=1,
        piece_weight=Decimal("1"),
        production_loss=Decimal("0"),
        bake_loss=Decimal("0"),
        total_dough_weight=Decimal("1"),
        total_flour_weight=Decimal("1"),
        expected_yield=Decimal("1"),
        expected_yield_per_piece=Decimal("1"),
        components=list(components),
    )


class PreparationIndexTests(MadeFlowTestCase):
    def test_depth_totals_and_product_columns_do_not_reorder_or_copy_components(self) -> None:
        root = component(10, grams="1")
        child = component(20, 10, 1, "voorbereiding", "0.1250")
        grandchild = component(30, 20, 2, "voorbereiding", "0.3750")
        other = component(10, grams="2")
        first = result(root, child, grandchild)
        with self.assertNumQueries(0):
            index = build_preparation_index([first, result(other)])
        self.assertEqual(index.section_order, [10, 20, 30])
        self.assertEqual(index.recipe_index[10], [(0, root), (1, other)])
        self.assertIs(index.product_comp_map[0][20], child)
        self.assertEqual(
            index.subtree_totals,
            [
                {30: Decimal("0.3750"), 20: Decimal("0.5000"), 10: Decimal("1.5000")},
                {10: Decimal("2")},
            ],
        )
        self.assertEqual(index.subtree_totals[0][20].as_tuple().exponent, -4)
        self.assertEqual(index.parent_children, {10: [20], 20: [30]})
        self.assertEqual(first.components, [root, child, grandchild])

    def test_duplicate_pair_keeps_first_role_and_order_but_last_component_per_product(self) -> None:
        basis = component(3, 1, 1, "basisdeeg", "1")
        later = component(3, 1, 1, "voorbereiding", "2")
        finishing = component(2, 1, 1, "afwerking", "0")
        with self.assertNumQueries(0):
            index = build_preparation_index([result(basis, finishing, later), result(later)])
        self.assertEqual(index.section_order, [3, 2])
        self.assertEqual(index.parent_children, {1: [3, 2]})
        self.assertEqual(index.parent_nonbasisdeeg_children, {1: [2]})
        self.assertEqual(index.recipe_index[3], [(0, basis), (0, later), (1, later)])
        self.assertIs(index.product_comp_map[0][3], later)
        self.assertEqual(
            index.subtree_totals, [{3: Decimal("2"), 2: Decimal("0")}, {3: Decimal("2")}]
        )

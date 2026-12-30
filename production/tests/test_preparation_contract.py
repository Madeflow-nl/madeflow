"""Contract van geladen receptresultaten: volgorde, verwijzingen en objectidentiteit."""

from datetime import date
from decimal import Decimal
from unittest.mock import patch

from core.test_base import MadeFlowTestCase
from production.dataclasses import (
    CategoryData,
    PreparationContext,
    ProductData,
    ProductionContext,
    TotalData,
)
from production.services.batch_preparation import ProductCalculationBundle
from production.services.preparation import build_preparation_context
from recipes.services.recipe_calc import CalculationResult, ComponentResult, IngredientResult


class PreparationContractTests(MadeFlowTestCase):
    day = date(2026, 5, 6)

    def component(
        self,
        rid: int,
        *,
        name: str = "",
        role: str | None = "hoofddeeg",
        parent: int | None = None,
        depth: int = 0,
        prep: int | None = None,
        grams: str | None = "1",
    ) -> ComponentResult:
        ingredients = (
            [] if grams is None else [IngredientResult("Bloem", 1, None, Decimal(grams), True)]
        )
        return ComponentResult(
            name or f"Recept {rid}",
            rid,
            role,
            prep,
            ingredients,
            parent_recipe_id=parent,
            depth=depth,
        )

    def result(self, *components: ComponentResult) -> CalculationResult:
        return CalculationResult(
            recipe_name=components[0].recipe_name,
            quantity=2,
            piece_weight=Decimal("500"),
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
            total_dough_weight=Decimal("1000"),
            total_flour_weight=Decimal("500"),
            expected_yield=Decimal("1000"),
            expected_yield_per_piece=Decimal("500"),
            components=list(components),
        )

    def context(self, groups: list[list[int]]) -> ProductionContext:
        categories = []
        for number, ids in enumerate(groups):
            products = [
                ProductData(pid, f"Product {pid}", True, 500, {}, TotalData(total=2)) for pid in ids
            ]
            categories.append(
                CategoryData(f"Categorie {number}", number, products, {}, TotalData())
            )
        return ProductionContext([self.day], categories, {}, TotalData())

    def build(
        self, results: dict[int, CalculationResult], groups: list[list[int]]
    ) -> PreparationContext:
        with (
            self.assertNumQueries(0),
            patch(
                "production.services.preparation.calculate",
                side_effect=AssertionError("Geen herberekening"),
            ),
        ):
            return build_preparation_context(
                self.context(groups), self.day, self.day, "Testbakker", precomputed=results
            )

    def test_columns_follow_categories_not_result_map_and_finishing_is_stably_last(self) -> None:
        finishing = self.component(3, name="Afwerking", role="afwerking")
        first = self.result(finishing, self.component(2, name="Z-hoofddeeg"))
        second = self.result(self.component(1, name="A-hoofddeeg"))
        context = self.build({10: second, 20: first}, [[20, 99], [10]])
        self.assertEqual([p.product_id for p in context.products], [20, 10])
        self.assertEqual(
            [s.label for s in context.production_sections],
            ["Z-hoofddeeg", "A-hoofddeeg", "Afwerking"],
        )
        self.assertEqual(context.production_sections[0].components, [first.components[1], None])
        self.assertEqual(context.production_sections[1].components, [None, second.components[0]])
        self.assertEqual(
            (context.date_from, context.date_to, context.bakery_name),
            (self.day, self.day, "Testbakker"),
        )

    def test_shared_child_uses_this_parent_role_and_keeps_zero_distinct_from_absent(self) -> None:
        standalone = self.component(9, name="Zelfstandig", role=None, grams="2")
        child = self.component(
            9, name="Kind", role="voorbereiding", parent=1, depth=1, prep=0, grams="0"
        )
        context = self.build(
            {
                1: self.result(standalone),
                2: self.result(self.component(1), child),
                3: self.result(self.component(1)),
            },
            [[1, 2, 3]],
        )
        parent = next(s for s in context.production_sections if s.label == "Recept 1")
        self.assertEqual(len(parent.child_refs), 1)
        ref = parent.child_refs[0]
        self.assertEqual((ref.label, ref.role), ("Kind (0u)", "voorbereiding"))
        self.assertEqual(ref.weights, [None, Decimal("0"), None])
        self.assertIsInstance(ref.total, Decimal)
        self.assertEqual(ref.total, Decimal("0"))

    def test_direct_child_reference_includes_subtree_decimal_without_grandchild_duplicate(
        self,
    ) -> None:
        root = self.component(1)
        child = self.component(2, parent=1, depth=1, role="voorbereiding", grams="0.1250")
        grandchild = self.component(3, parent=2, depth=2, role="voorbereiding", grams="0.3750")
        context = self.build({1: self.result(root, child, grandchild)}, [[1]])
        root_ref = context.production_sections[0].child_refs
        self.assertEqual(len(root_ref), 1)
        self.assertEqual(root_ref[0].label, "Recept 2")
        self.assertEqual(root_ref[0].weights, [Decimal("0.5000")])
        self.assertIsInstance(root_ref[0].weights[0], Decimal)
        child_section = next(s for s in context.preparation_sections if s.label == "Recept 2")
        self.assertEqual(child_section.child_refs[0].weights, [Decimal("0.3750")])

    def test_prepared_finishing_shares_the_same_section_on_both_pages_including_zero_hours(
        self,
    ) -> None:
        for hours in (None, 0, 8):
            with self.subTest(hours=hours):
                comp = self.component(1, role="afwerking", prep=hours)
                context = self.build({1: self.result(comp)}, [[1]])
                self.assertEqual(len(context.production_sections), 1)
                if hours is None:
                    self.assertEqual(context.preparation_sections, [])
                else:
                    self.assertIs(context.preparation_sections[0], context.production_sections[0])
                    self.assertIs(context.production_sections[0].components[0], comp)
                    self.assertEqual(context.preparation_sections[0].prep_notes, f"{hours}u")

    def test_empty_wrapper_survives_only_with_non_basisdeeg_child(self) -> None:
        for role in (None, "basisdeeg", "voorbereiding"):
            with self.subTest(role=role):
                components = [self.component(1, name="Wrapper", role=None, grams=None)]
                if role is not None:
                    components.append(self.component(2, role=role, parent=1, depth=1))
                context = self.build({1: self.result(*components)}, [[1]])
                wrappers = [s for s in context.production_sections if s.label == "Wrapper"]
                self.assertEqual(len(wrappers), int(role == "voorbereiding"))
                if wrappers:
                    self.assertEqual(wrappers[0].child_refs[0].role, "voorbereiding")

    def test_duplicate_component_keeps_first_label_but_last_column_value(self) -> None:
        first = self.component(1, name="Eerste", grams="2")
        last = self.component(1, name="Laatste", grams="3")
        context = self.build({1: self.result(first, last)}, [[1]])
        self.assertEqual(len(context.production_sections), 1)
        self.assertEqual(context.production_sections[0].label, "Eerste")
        self.assertIs(context.production_sections[0].components[0], last)

    def test_explicit_empty_results_never_recalculate(self) -> None:
        context = self.build({}, [[1]])
        self.assertEqual(context.products, [])
        self.assertEqual(context.preparation_sections, [])
        self.assertEqual(context.production_sections, [])

    def test_two_precomputed_sources_are_rejected_before_query_or_calculation(self) -> None:
        with (
            self.assertNumQueries(0),
            patch(
                "production.services.preparation.calculate",
                side_effect=AssertionError("Geen berekening"),
            ),
            self.assertRaisesRegex(ValueError, "niet allebei"),
        ):
            build_preparation_context(
                self.context([[1]]),
                self.day,
                self.day,
                "Testbakker",
                precomputed={},
                calculation_bundle=ProductCalculationBundle(results={}, batch_plans={}),
            )

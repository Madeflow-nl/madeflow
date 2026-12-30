"""Secties behouden paginadeling, Decimal-gewichten en gedeelde objecten."""

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from production.services.preparation_index import build_preparation_index
from production.services.preparation_sections import build_preparation_sections
from production.tests.test_services_preparation_index import component, result


class PreparationSectionsTests(MadeFlowTestCase):
    def test_page_order_and_shared_finishing_preserve_input_objects(self) -> None:
        finishing = component(3, role="afwerking")
        finishing.prep_time_hours = 0
        root = component(1, grams="1")
        child = component(2, 1, 1, "voorbereiding", "0.1250")
        child.prep_time_hours = 8
        grandchild = component(4, 2, 2, "voorbereiding", "0.3750")
        with self.assertNumQueries(0):
            index = build_preparation_index(
                [result(finishing, root, child, grandchild), result(root)]
            )
            preparation, production = build_preparation_sections(index, 2)
        self.assertEqual([s.label for s in preparation], ["Recept 4", "Recept 2", "Recept 3"])
        self.assertEqual([s.label for s in production], ["Recept 1", "Recept 3"])
        self.assertIs(preparation[2], production[1])
        self.assertIs(production[1].components[0], finishing)
        self.assertIsNone(production[1].components[1])
        ref = production[0].child_refs[0]
        self.assertEqual((ref.label, ref.role), ("Recept 2 (8u)", "voorbereiding"))
        self.assertEqual(ref.weights, [Decimal("0.5000"), None])
        self.assertEqual(ref.total.as_tuple().exponent, -4)
        self.assertEqual(len(production[0].child_refs), 1)

    def test_empty_wrapper_selection_and_empty_input_use_no_queries(self) -> None:
        wrapper = component(1)
        wrapper.ingredients = []
        for role in ("basisdeeg", "voorbereiding"):
            with self.subTest(role=role), self.assertNumQueries(0):
                child = component(2, 1, 1, role)
                index = build_preparation_index([result(wrapper, child)])
                _, production = build_preparation_sections(index, 1)
                self.assertEqual(
                    any(s.label == "Recept 1" for s in production), role == "voorbereiding"
                )
        with self.assertNumQueries(0):
            self.assertEqual(build_preparation_sections(build_preparation_index([]), 0), ([], []))

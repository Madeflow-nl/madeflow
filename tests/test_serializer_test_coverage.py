"""Test-of-test voor de serializer-test-coverage gate.

Test de CHECK-logica met inline diff-snippets en tmp-dirs, niet de
productiecode. Voorkomt dat een stille bug in de parser alle violations
onzichtbaar maakt (de SafeTenantManager-les).

Zie ``audit_checks/serializer_test_coverage.py``.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from django.test import TestCase

from audit_checks.serializer_test_coverage import (
    class_has_test,
    find_violations,
    parse_new_serializer_classes,
)


class ParseNewSerializerClassesTests(TestCase):
    """De diff-parser herkent precies de juiste nieuwe serializer-classes."""

    def test_detects_new_top_level_class(self) -> None:
        diff = (
            "diff --git a/orders/serializers.py b/orders/serializers.py\n"
            "--- a/orders/serializers.py\n"
            "+++ b/orders/serializers.py\n"
            "@@ -0,0 +1 @@\n"
            "+class OrderSerializer(ModelSerializer):\n"
        )
        self.assertEqual(
            parse_new_serializer_classes(diff),
            [("orders/serializers.py", "orders", "OrderSerializer")],
        )

    def test_detects_class_in_serializers_package(self) -> None:
        diff = "+++ b/api/serializers/webshop.py\n+class CatalogSerializer(Serializer):\n"
        self.assertEqual(
            parse_new_serializer_classes(diff),
            [("api/serializers/webshop.py", "api", "CatalogSerializer")],
        )

    def test_ignores_indented_nested_class(self) -> None:
        diff = "+++ b/orders/serializers.py\n+    class Meta:\n"
        self.assertEqual(parse_new_serializer_classes(diff), [])

    def test_ignores_non_serializer_file(self) -> None:
        diff = "+++ b/orders/models.py\n+class Order(models.Model):\n"
        self.assertEqual(parse_new_serializer_classes(diff), [])

    def test_ignores_context_line_not_added(self) -> None:
        # Een bestaande class-regel (context, geen leading +) telt niet mee.
        diff = "+++ b/orders/serializers.py\n class Bestaande(Serializer):\n"
        self.assertEqual(parse_new_serializer_classes(diff), [])

    def test_string_literal_containing_class_is_not_a_class(self) -> None:
        diff = '+++ b/orders/serializers.py\n+    msg = "class Foo"\n'
        self.assertEqual(parse_new_serializer_classes(diff), [])


class ClassHasTestTests(TestCase):
    """De test-lookup vindt een class-naam in de juiste test-bestanden."""

    def test_finds_class_in_tests_serializers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp)
            (app / "tests_serializers.py").write_text("from x import OrderSerializer\n")
            self.assertTrue(class_has_test("OrderSerializer", app))

    def test_finds_class_in_tests_package(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp)
            (app / "tests").mkdir()
            (app / "tests" / "tests_serializers_ingredient.py").write_text(
                "IngredientSerializer()\n"
            )
            self.assertTrue(class_has_test("IngredientSerializer", app))

    def test_finds_class_in_test_serializers_prefix(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp)
            (app / "tests").mkdir()
            (app / "tests" / "test_serializers.py").write_text("CatalogSerializer\n")
            self.assertTrue(class_has_test("CatalogSerializer", app))

    def test_missing_test_returns_false(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp)
            (app / "tests_serializers.py").write_text("IetsAnders\n")
            self.assertFalse(class_has_test("OrderSerializer", app))


class FindViolationsTests(TestCase):
    """End-to-end op de pure laag: nieuwe class zonder test = violation."""

    def test_new_class_without_test_is_violation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "orders").mkdir()
            (root / "orders" / "tests_serializers.py").write_text("# leeg\n")
            diff = "+++ b/orders/serializers.py\n+class OrderSerializer(Serializer):\n"
            violations = find_violations(diff, root)
            self.assertEqual(len(violations), 1)
            self.assertEqual(violations[0].classname, "OrderSerializer")

    def test_new_class_with_test_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "orders").mkdir()
            (root / "orders" / "tests_serializers.py").write_text("OrderSerializer(data={})\n")
            diff = "+++ b/orders/serializers.py\n+class OrderSerializer(Serializer):\n"
            self.assertEqual(find_violations(diff, root), [])

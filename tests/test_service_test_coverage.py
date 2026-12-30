"""Test-of-test voor de service-test-coverage gate.

Test de CHECK-logica met inline diff-snippets en tmp-dirs, niet de
productiecode. Voorkomt dat een stille bug in de parser alle violations onzichtbaar
maakt (de SafeTenantManager-les: een gate zonder eigen test kan stil breken).

Zie ``audit_checks/service_test_coverage.py``.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from django.test import TestCase

from audit_checks.service_test_coverage import (
    find_violations,
    function_has_test,
    parse_new_service_functions,
)


class ParseNewServiceFunctionsTests(TestCase):
    """De diff-parser herkent precies de juiste nieuwe functies."""

    def test_detects_new_module_level_public_function(self) -> None:
        diff = (
            "diff --git a/customers/services.py b/customers/services.py\n"
            "--- a/customers/services.py\n"
            "+++ b/customers/services.py\n"
            "@@ -0,0 +1 @@\n"
            "+def bereken_korting(account):\n"
        )
        self.assertEqual(
            parse_new_service_functions(diff),
            [("customers/services.py", "customers", "bereken_korting")],
        )

    def test_detects_function_in_services_package(self) -> None:
        diff = "+++ b/orders/services/order_create.py\n+def maak_order(data):\n"
        self.assertEqual(
            parse_new_service_functions(diff),
            [("orders/services/order_create.py", "orders", "maak_order")],
        )

    def test_ignores_private_function(self) -> None:
        diff = "+++ b/customers/services.py\n+def _intern(x):\n"
        self.assertEqual(parse_new_service_functions(diff), [])

    def test_ignores_dunder_function(self) -> None:
        diff = "+++ b/customers/services.py\n+def __magic__(x):\n"
        self.assertEqual(parse_new_service_functions(diff), [])

    def test_ignores_class_method_indented(self) -> None:
        diff = "+++ b/customers/services.py\n+    def methode(self):\n"
        self.assertEqual(parse_new_service_functions(diff), [])

    def test_ignores_async_def(self) -> None:
        diff = "+++ b/customers/services.py\n+async def haal_op(x):\n"
        self.assertEqual(parse_new_service_functions(diff), [])

    def test_ignores_non_service_file(self) -> None:
        diff = "+++ b/customers/views.py\n+def een_view(request):\n"
        self.assertEqual(parse_new_service_functions(diff), [])

    def test_ignores_context_line_not_added(self) -> None:
        # Een bestaande def-regel (context, geen leading +) telt niet mee.
        diff = "+++ b/customers/services.py\n def bestaande(x):\n"
        self.assertEqual(parse_new_service_functions(diff), [])

    def test_string_literal_containing_def_is_not_a_module_def(self) -> None:
        # Een toegevoegde regel waar 'def' binnen een string/indent staat matcht niet.
        diff = '+++ b/customers/services.py\n+    msg = "def foo()"\n'
        self.assertEqual(parse_new_service_functions(diff), [])


class FunctionHasTestTests(TestCase):
    """De test-lookup vindt een functienaam in de juiste test-bestanden."""

    def test_finds_function_in_tests_services(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp)
            (app / "tests_services.py").write_text("from x import bereken_korting\n")
            self.assertTrue(function_has_test("bereken_korting", app))

    def test_finds_function_in_tests_package(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp)
            (app / "tests").mkdir()
            (app / "tests" / "test_services.py").write_text("maak_order(data)\n")
            self.assertTrue(function_has_test("maak_order", app))

    def test_missing_test_returns_false(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app = Path(tmp)
            (app / "tests_services.py").write_text("iets_anders()\n")
            self.assertFalse(function_has_test("bereken_korting", app))


class FindViolationsTests(TestCase):
    """End-to-end op de pure laag: nieuwe functie zonder test = violation."""

    def test_new_function_without_test_is_violation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "customers").mkdir()
            (root / "customers" / "tests_services.py").write_text("# leeg\n")
            diff = "+++ b/customers/services.py\n+def bereken_korting(account):\n"
            violations = find_violations(diff, root)
            self.assertEqual(len(violations), 1)
            self.assertEqual(violations[0].funcname, "bereken_korting")

    def test_new_function_with_test_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "customers").mkdir()
            (root / "customers" / "tests_services.py").write_text("bereken_korting(a)\n")
            diff = "+++ b/customers/services.py\n+def bereken_korting(account):\n"
            self.assertEqual(find_violations(diff, root), [])

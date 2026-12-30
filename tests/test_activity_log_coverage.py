"""Test-of-test voor de activity-log-coverage gate.

Test de CHECK-logica met inline diff-snippets, niet de productiecode. Voorkomt
dat een stille bug in de parser of de mutatie-heuristiek alle violations
onzichtbaar maakt (de SafeTenantManager-les: een gate zonder eigen test kan
stil breken).

Zie ``audit_checks/activity_log_coverage.py``.
"""

from __future__ import annotations

from django.test import TestCase

from audit_checks.activity_log_coverage import (
    find_violations,
    function_has_marker,
    function_logs_activity,
    function_mutates,
    parse_new_service_functions,
)

_HEADER = "+++ b/orders/services/uitgifte.py\n"


def _diff(*body_lines: str) -> str:
    """Bouw een diff-snippet: nieuwe publieke service-functie met deze body."""
    lines = [_HEADER, "+def geef_order_uit(order, actor):\n"]
    lines += [f"+{line}\n" for line in body_lines]
    return "".join(lines)


class ParseNewServiceFunctionsTests(TestCase):
    """De diff-parser herkent nieuwe functies en bakent hun body correct af."""

    def test_captures_function_with_body(self) -> None:
        functions = parse_new_service_functions(
            _diff("    order.status = 'done'", "    order.save()")
        )
        self.assertEqual(len(functions), 1)
        self.assertEqual(functions[0].funcname, "geef_order_uit")
        self.assertIn("order.save()", functions[0].body)

    def test_multiline_signature_closing_paren_stays_in_body(self) -> None:
        # ") -> Order:" op kolom 0 is signatuur-vervolg, geen body-einde.
        diff = (
            _HEADER + "+def geef_order_uit(\n"
            "+    order,\n"
            "+) -> Order:\n"
            "+    order.save()\n"
        )
        functions = parse_new_service_functions(diff)
        self.assertEqual(len(functions), 1)
        self.assertIn("order.save()", functions[0].body)

    def test_body_stops_at_next_module_level_def(self) -> None:
        diff = _HEADER + "+def eerste(x):\n" "+    x.save()\n" "+def tweede(y):\n" "+    return y\n"
        functions = parse_new_service_functions(diff)
        self.assertEqual([f.funcname for f in functions], ["eerste", "tweede"])
        self.assertNotIn("return y", functions[0].body)

    def test_private_function_is_out_of_scope(self) -> None:
        diff = _HEADER + "+def _intern(x):\n+    x.save()\n"
        self.assertEqual(parse_new_service_functions(diff), [])

    def test_class_method_is_out_of_scope(self) -> None:
        diff = _HEADER + "+    def methode(self):\n+        self.obj.save()\n"
        self.assertEqual(parse_new_service_functions(diff), [])

    def test_non_service_file_is_out_of_scope(self) -> None:
        diff = "+++ b/orders/views.py\n+def een_view(request):\n+    obj.save()\n"
        self.assertEqual(parse_new_service_functions(diff), [])

    def test_existing_def_as_context_line_is_out_of_scope(self) -> None:
        # Gewijzigde bestaande functie: def-regel is context (' '), niet '+'.
        diff = _HEADER + " def bestaande(order):\n+    order.save()\n"
        self.assertEqual(parse_new_service_functions(diff), [])


class MutationHeuristicTests(TestCase):
    """De smalle mutatie-heuristiek vangt model-mutaties, geen dict-werk."""

    def test_save_is_mutation(self) -> None:
        self.assertTrue(function_mutates("    order.save()"))

    def test_delete_is_mutation(self) -> None:
        self.assertTrue(function_mutates("    line.delete()"))

    def test_objects_create_is_mutation(self) -> None:
        self.assertTrue(function_mutates("    Order.objects.create(tenant=t)"))

    def test_queryset_update_is_mutation(self) -> None:
        self.assertTrue(function_mutates("    Order.objects.filter(pk=1).update(x=2)"))

    def test_qs_update_is_mutation(self) -> None:
        self.assertTrue(function_mutates("    qs.update(status='done')"))

    def test_dict_update_is_not_a_mutation(self) -> None:
        self.assertFalse(function_mutates("    totalen.update({'btw': bedrag})"))


class PassConditionTests(TestCase):
    """Een log-aanroep of een marker met reden telt; lege marker niet."""

    def test_log_activity_call_counts(self) -> None:
        self.assertTrue(function_logs_activity("    log_activity(tenant=t, actor=a)"))

    def test_log_wrapper_call_counts(self) -> None:
        self.assertTrue(function_logs_activity("    log_kassa_retour(order, bedrag=b)"))

    def test_logger_info_does_not_count(self) -> None:
        self.assertFalse(function_logs_activity("    logger.info('order uitgegeven')"))

    def test_marker_with_reason_counts(self) -> None:
        self.assertTrue(function_has_marker("    # audit: geen gebruikersactie - cron-opschoning"))

    def test_empty_marker_without_reason_does_not_count(self) -> None:
        self.assertFalse(function_has_marker("    # audit:"))
        self.assertFalse(function_has_marker("    # audit: geen gebruikersactie -"))


class FindViolationsTests(TestCase):
    """End-to-end op de pure laag: de zeven spec-gevallen."""

    def test_new_mutating_function_without_log_or_marker_is_caught(self) -> None:
        violations = find_violations(_diff("    order.status = 'done'", "    order.save()"))
        self.assertEqual(len(violations), 1)
        self.assertEqual(violations[0].funcname, "geef_order_uit")
        self.assertEqual(violations[0].filename, "orders/services/uitgifte.py")

    def test_stille_verwijdering_is_beperkt_tot_de_afgesproken_service(self) -> None:
        pad = "orders/services/order_delete.py"
        body = "    with geen_audit():\n+        order.delete()"
        for bestand, naam, code, verwacht in [
            (pad, "verwijder", body, 0),
            (pad, "verwijder", "    order.delete()", 1),
            (pad, "annuleer", body, 1),
            ("orders/services/uitgifte.py", "verwijder", body, 1),
        ]:
            with self.subTest(bestand=bestand, naam=naam, code=code):
                diff = f"+++ b/{bestand}\n+def {naam}(order):\n+{code}\n"
                self.assertEqual(len(find_violations(diff)), verwacht)

    def test_same_function_with_log_activity_passes(self) -> None:
        violations = find_violations(
            _diff("    order.save()", "    log_activity(tenant=t, actor=a, action='x')")
        )
        self.assertEqual(violations, [])

    def test_same_function_with_log_wrapper_passes(self) -> None:
        violations = find_violations(
            _diff("    order.save()", "    log_kassa_retour(order, bedrag=b)")
        )
        self.assertEqual(violations, [])

    def test_dict_update_without_queryset_context_passes_without_marker(self) -> None:
        violations = find_violations(_diff("    totalen.update({'btw': bedrag})"))
        self.assertEqual(violations, [])

    def test_objects_create_with_marker_in_body_passes(self) -> None:
        violations = find_violations(
            _diff(
                "    # audit: geen gebruikersactie - cron",
                "    Snapshot.objects.create(tenant=t)",
            )
        )
        self.assertEqual(violations, [])

    def test_private_function_and_class_method_are_out_of_scope(self) -> None:
        diff = (
            _HEADER + "+def _intern(order):\n"
            "+    order.save()\n"
            "+    def methode(self):\n"
            "+        self.obj.delete()\n"
        )
        self.assertEqual(find_violations(diff), [])

    def test_changed_existing_function_is_out_of_scope(self) -> None:
        # Forward-looking: een extra .save( in een bestaande functie passeert.
        diff = _HEADER + " def bestaande(order):\n+    order.save()\n"
        self.assertEqual(find_violations(diff), [])

    def test_marker_above_def_instead_of_in_body_is_caught(self) -> None:
        # De marker moet IN de body staan, niet erboven.
        diff = (
            _HEADER + "+# audit: geen gebruikersactie - cron\n"
            "+def geef_order_uit(order):\n"
            "+    order.save()\n"
        )
        self.assertEqual(len(find_violations(diff)), 1)

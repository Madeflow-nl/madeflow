"""Tests voor de pure hele-batchplanner.

`SimpleTestCase`: de planner krijgt alleen positieve gehele getallen en raakt
geen model of database. Batchtelling is bewust op stuks, nooit op gewicht.
"""

from __future__ import annotations

from inspect import signature

from django.test import SimpleTestCase

from production.services.batch_planning import plan_batches


class BatchPlanningTests(SimpleTestCase):
    def test_one_piece_plans_one_complete_batch(self) -> None:
        plan = plan_batches(required_quantity=1, batch_size=42)

        self.assertEqual(plan.batch_count, 1)
        self.assertEqual(plan.planned_quantity, 42)

    def test_exact_batch_does_not_round_up_again(self) -> None:
        plan = plan_batches(required_quantity=42, batch_size=42)

        self.assertEqual(plan.batch_count, 1)
        self.assertEqual(plan.planned_quantity, 42)

    def test_one_piece_over_batch_size_plans_two_batches(self) -> None:
        plan = plan_batches(required_quantity=43, batch_size=42)

        self.assertEqual(plan.batch_count, 2)
        self.assertEqual(plan.planned_quantity, 84)

    def test_exact_two_batches_do_not_round_up_again(self) -> None:
        plan = plan_batches(required_quantity=84, batch_size=42)

        self.assertEqual(plan.batch_count, 2)
        self.assertEqual(plan.planned_quantity, 84)

    def test_non_positive_required_quantity_fails_closed(self) -> None:
        for required_quantity in (0, -1):
            with self.subTest(required_quantity=required_quantity):
                with self.assertRaisesRegex(ValueError, "required_quantity"):
                    plan_batches(required_quantity=required_quantity, batch_size=42)

    def test_non_positive_batch_size_fails_closed(self) -> None:
        for batch_size in (0, -1):
            with self.subTest(batch_size=batch_size):
                with self.assertRaisesRegex(ValueError, "batch_size"):
                    plan_batches(required_quantity=42, batch_size=batch_size)

    def test_very_large_quantity_uses_integer_arithmetic(self) -> None:
        required_quantity = 10**400 + 1

        plan = plan_batches(required_quantity=required_quantity, batch_size=42)

        expected_batches = (required_quantity + 41) // 42
        self.assertEqual(plan.batch_count, expected_batches)
        self.assertEqual(plan.planned_quantity, expected_batches * 42)

    def test_batch_counting_has_no_weight_input(self) -> None:
        parameters = signature(plan_batches).parameters

        self.assertEqual(set(parameters), {"required_quantity", "batch_size"})

"""Tests for core constants."""

from __future__ import annotations

from django.test import TestCase

from core.constants import (
    EU_ALLERGEN_CODES,
    EU_ALLERGEN_HINTS,
    EU_ALLERGEN_LABELS,
    EU_ALLERGENS,
    ORDER_STATUS_COMPLETED,
    ORDER_STATUS_PROCESSING,
    ORDER_STATUS_READY_PICKUP,
    ORDER_STATUS_READY_SHIPPING,
    PRODUCTION_STATUSES,
)


class EUAllergenConstantsTest(TestCase):
    """Tests for EU allergen constants."""

    def test_has_14_entries(self) -> None:
        self.assertEqual(len(EU_ALLERGENS), 14)

    def test_codes_unique(self) -> None:
        self.assertEqual(len(EU_ALLERGEN_CODES), len(set(EU_ALLERGEN_CODES)))

    def test_codes_all_lowercase(self) -> None:
        for code in EU_ALLERGEN_CODES:
            self.assertEqual(code, code.lower(), f"Code '{code}' is not lowercase")

    def test_labels_complete(self) -> None:
        """Every code has a Dutch label."""
        for code in EU_ALLERGEN_CODES:
            self.assertIn(code, EU_ALLERGEN_LABELS)
            self.assertTrue(len(EU_ALLERGEN_LABELS[code]) > 0)

    def test_hints_complete(self) -> None:
        """Every code has at least one search term."""
        for code in EU_ALLERGEN_CODES:
            self.assertIn(code, EU_ALLERGEN_HINTS)
            self.assertGreater(len(EU_ALLERGEN_HINTS[code]), 0)

    def test_codes_tuple_matches_allergens(self) -> None:
        """EU_ALLERGEN_CODES is derived from EU_ALLERGENS."""
        expected = tuple(code for code, _, _ in EU_ALLERGENS)
        self.assertEqual(EU_ALLERGEN_CODES, expected)


class ProductionStatusesTest(TestCase):
    """Tests for PRODUCTION_STATUSES constant."""

    def test_completed_not_in_production_statuses(self) -> None:
        """Completed orders should not count in production matrix."""
        self.assertNotIn(ORDER_STATUS_COMPLETED, PRODUCTION_STATUSES)

    def test_contains_active_production_statuses(self) -> None:
        """Processing and ready statuses must be in PRODUCTION_STATUSES."""
        self.assertIn(ORDER_STATUS_PROCESSING, PRODUCTION_STATUSES)
        self.assertIn(ORDER_STATUS_READY_PICKUP, PRODUCTION_STATUSES)
        self.assertIn(ORDER_STATUS_READY_SHIPPING, PRODUCTION_STATUSES)

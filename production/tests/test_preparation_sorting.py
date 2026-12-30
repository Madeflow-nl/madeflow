"""Tests voor production.services.preparation._sort_preparation_sections.

Pure-functie tests, geen DB-fixtures nodig (vandaar bare TestCase
in plaats van PreparationTestBase).
"""

from __future__ import annotations

from django.test import TestCase

from production.dataclasses import PreparationSection
from production.services.preparation import _sort_preparation_sections
from recipes.services.recipe_calc import ComponentResult


class SorteerlogicaTests(TestCase):
    """j) _sort_preparation_sections() pure functie test."""

    def test_sort_by_depth_desc(self) -> None:
        """Sectie met depth=2 staat voor sectie met depth=1."""
        comp_d2 = ComponentResult(
            recipe_name="Desem",
            recipe_id=1,
            role="voorbereiding",
            prep_time_hours=24,
            ingredients=[],
            depth=2,
        )
        comp_d1 = ComponentResult(
            recipe_name="Voordeeg",
            recipe_id=2,
            role="voorbereiding",
            prep_time_hours=16,
            ingredients=[],
            depth=1,
        )
        section_shallow = PreparationSection(
            label="Voordeeg",
            prep_notes="16u",
            components=[comp_d1],
        )
        section_deep = PreparationSection(
            label="Desem",
            prep_notes="24u",
            components=[comp_d2],
        )

        result = _sort_preparation_sections([section_shallow, section_deep])

        self.assertEqual(result[0].label, "Desem")
        self.assertEqual(result[1].label, "Voordeeg")

    def test_sort_by_prep_time_desc(self) -> None:
        """Bij gelijke depth: langste prep_time eerst."""
        comp_a = ComponentResult(
            recipe_name="Voordeeg",
            recipe_id=1,
            role="voorbereiding",
            prep_time_hours=16,
            ingredients=[],
            depth=1,
        )
        comp_b = ComponentResult(
            recipe_name="Soaker",
            recipe_id=2,
            role="voorbereiding",
            prep_time_hours=8,
            ingredients=[],
            depth=1,
        )
        section_short = PreparationSection(
            label="Soaker",
            prep_notes="8u",
            components=[comp_b],
        )
        section_long = PreparationSection(
            label="Voordeeg",
            prep_notes="16u",
            components=[comp_a],
        )

        result = _sort_preparation_sections([section_short, section_long])

        self.assertEqual(result[0].label, "Voordeeg")
        self.assertEqual(result[1].label, "Soaker")

    def test_sort_alphabetical_tiebreak(self) -> None:
        """Bij gelijke depth en prep_time: alfabetisch op label."""
        comp_a = ComponentResult(
            recipe_name="Alfa",
            recipe_id=1,
            role="voorbereiding",
            prep_time_hours=12,
            ingredients=[],
            depth=1,
        )
        comp_b = ComponentResult(
            recipe_name="Beta",
            recipe_id=2,
            role="voorbereiding",
            prep_time_hours=12,
            ingredients=[],
            depth=1,
        )
        section_b = PreparationSection(
            label="Beta",
            prep_notes="12u",
            components=[comp_b],
        )
        section_a = PreparationSection(
            label="Alfa",
            prep_notes="12u",
            components=[comp_a],
        )

        result = _sort_preparation_sections([section_b, section_a])

        self.assertEqual(result[0].label, "Alfa")
        self.assertEqual(result[1].label, "Beta")

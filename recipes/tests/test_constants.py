"""
Tests for recipe constants and utility functions.
"""

from __future__ import annotations

from django.test import TestCase

from recipes.constants import IngredientCategory, guess_category


class GuessCategoryTests(TestCase):
    """Tests for the guess_category function."""

    def test_flour_exact_match(self) -> None:
        """'bloem' as exact word should match."""
        self.assertEqual(guess_category("bloem"), IngredientCategory.BLOEM)

    def test_flour_compound_suffix(self) -> None:
        """'bloem' at end of compound word should match (Tarwebloem, Speltbloem)."""
        self.assertEqual(guess_category("Tarwebloem"), IngredientCategory.BLOEM)
        self.assertEqual(guess_category("Speltbloem"), IngredientCategory.BLOEM)
        self.assertEqual(guess_category("Patentbloem"), IngredientCategory.BLOEM)

    def test_flour_with_suffix(self) -> None:
        """'bloem' followed by type should match (Tarwebloem Type 550)."""
        self.assertEqual(guess_category("Tarwebloem Type 550"), IngredientCategory.BLOEM)

    def test_meel_suffix(self) -> None:
        """'meel' at end of compound word should match."""
        self.assertEqual(guess_category("Roggemeel"), IngredientCategory.BLOEM)
        self.assertEqual(guess_category("Speltmeel"), IngredientCategory.BLOEM)
        self.assertEqual(guess_category("Volkorenmeel"), IngredientCategory.BLOEM)

    def test_volkoren_match(self) -> None:
        """'volkoren' should match as flour."""
        self.assertEqual(guess_category("Volkoren"), IngredientCategory.BLOEM)

    def test_zonnebloempitten_not_flour(self) -> None:
        """'Zonnebloempitten' should NOT be flour - 'bloem' is in the middle."""
        self.assertEqual(guess_category("Zonnebloempitten"), IngredientCategory.OVERIG)
        self.assertEqual(guess_category("zonnebloempitten"), IngredientCategory.OVERIG)
        self.assertEqual(guess_category("Zonnebloempit"), IngredientCategory.OVERIG)

    def test_water_match(self) -> None:
        """Water should be vloeistof."""
        self.assertEqual(guess_category("Water"), IngredientCategory.VLOEISTOF)
        self.assertEqual(guess_category("Water / H2O"), IngredientCategory.VLOEISTOF)

    def test_melk_match(self) -> None:
        """Melk should be vloeistof."""
        self.assertEqual(guess_category("Melk"), IngredientCategory.VLOEISTOF)
        self.assertEqual(guess_category("Karnemelk"), IngredientCategory.VLOEISTOF)

    def test_desem_match(self) -> None:
        """Desem should be gist_desem."""
        self.assertEqual(guess_category("Speltdesem"), IngredientCategory.GIST_DESEM)
        self.assertEqual(guess_category("Roggedesem"), IngredientCategory.GIST_DESEM)
        self.assertEqual(guess_category("Tarwedesem"), IngredientCategory.GIST_DESEM)

    def test_gist_match(self) -> None:
        """Gist should be gist_desem."""
        self.assertEqual(guess_category("Bakkersgist"), IngredientCategory.GIST_DESEM)
        self.assertEqual(guess_category("Droge gist"), IngredientCategory.GIST_DESEM)

    def test_boter_match(self) -> None:
        """Boter should be vet."""
        self.assertEqual(guess_category("Boter"), IngredientCategory.VET)

    def test_olie_match(self) -> None:
        """Olie should be vet."""
        self.assertEqual(guess_category("Olijfolie"), IngredientCategory.VET)

    def test_zout_match(self) -> None:
        """Zout should be zout."""
        self.assertEqual(guess_category("Zout"), IngredientCategory.ZOUT)

    def test_overig_fallback(self) -> None:
        """Unknown ingredients should be overig."""
        self.assertEqual(guess_category("Suiker"), IngredientCategory.OVERIG)
        self.assertEqual(guess_category("Eieren"), IngredientCategory.OVERIG)
        self.assertEqual(guess_category("Random Ingredient"), IngredientCategory.OVERIG)

    def test_case_insensitive(self) -> None:
        """Matching should be case-insensitive."""
        self.assertEqual(guess_category("TARWEBLOEM"), IngredientCategory.BLOEM)
        self.assertEqual(guess_category("roggemeel"), IngredientCategory.BLOEM)
        self.assertEqual(guess_category("WATER"), IngredientCategory.VLOEISTOF)

"""Voordeur-tests batch_invoer op RecipeProductionUpdateSerializer (COMMIT_3).

Sinds R16e is het stuksgewicht nooit invoer (per stuk en per batch): een meegegeven
stuksgewicht is een onbekend veld (gesloten lijst) met de melding "herlaad"; het batchgewicht
(``batch_g``) is de invoer.
"""

from __future__ import annotations

from django.test import TestCase

from recipes.serializers import RecipeProductionUpdateSerializer


class RecipeProductionUpdateBatchInvoerTests(TestCase):
    """Cross-field-validatie rond batch_invoer."""

    def test_batch_aan_met_final_weight_wordt_geweigerd(self) -> None:
        s = RecipeProductionUpdateSerializer(data={"batch_invoer": True, "final_weight": "95"})
        self.assertFalse(s.is_valid())
        self.assertIn("herlaad", str(s.errors))

    def test_batch_aan_zonder_final_weight_is_geldig(self) -> None:
        s = RecipeProductionUpdateSerializer(data={"batch_invoer": True, "default_quantity": 42})
        self.assertTrue(s.is_valid(), s.errors)
        self.assertTrue(s.validated_data["batch_invoer"])

    def test_per_stuk_met_final_weight_wordt_ook_geweigerd(self) -> None:
        """R16e: ook per stuk is het stuksgewicht geen invoer (een oud open scherm: herlaad)."""
        s = RecipeProductionUpdateSerializer(data={"batch_invoer": False, "final_weight": "800"})
        self.assertFalse(s.is_valid())
        self.assertIn("final_weight", str(s.errors))
        self.assertIn("herlaad", str(s.errors))

    def test_batch_g_is_de_invoer_en_moet_positief_zijn(self) -> None:
        s = RecipeProductionUpdateSerializer(data={"batch_g": "1650.5"})
        self.assertTrue(s.is_valid(), s.errors)
        for fout in ("0", "-5", "abc"):
            self.assertFalse(RecipeProductionUpdateSerializer(data={"batch_g": fout}).is_valid())

    def test_alleen_batch_invoer_telt_als_minimaal_1_veld(self) -> None:
        s = RecipeProductionUpdateSerializer(data={"batch_invoer": True})
        self.assertTrue(s.is_valid(), s.errors)

    def test_oude_sleutel_batch_gewicht_wijst_naar_batch_g(self) -> None:
        """R16i deel 1a: de melding botst niet meer met het veld Batchgewicht (R16e)."""
        s = RecipeProductionUpdateSerializer(data={"batch_gewicht": "5000"})
        self.assertFalse(s.is_valid())
        fout = str(s.errors["batch_gewicht"])
        self.assertIn("batch_g", fout)
        self.assertIn("Herlaad", fout)
        self.assertNotIn("Een los batchgewicht bestaat niet meer", fout)
        leeg = RecipeProductionUpdateSerializer(data={"batch_gewicht": "", "default_quantity": 3})
        self.assertTrue(leeg.is_valid(), leeg.errors)

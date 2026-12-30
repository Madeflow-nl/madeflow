"""RecipeOpslaanSerializer (COMMIT_R12a): gesloten lijst, twee delen, volg standaard."""

from __future__ import annotations

from django.test import SimpleTestCase

from recipes.serializers import RecipeOpslaanSerializer

_GELADEN = "2026-12-08T10:00:00+00:00"


class RecipeOpslaanSerializerTests(SimpleTestCase):
    def test_alleen_productie_met_guard_is_geldig(self) -> None:
        s = RecipeOpslaanSerializer(
            data={"productie": {"default_quantity": 4}, "loaded_updated_at": _GELADEN}
        )
        self.assertTrue(s.is_valid(), s.errors)

    def test_zonder_guard_ongeldig(self) -> None:
        s = RecipeOpslaanSerializer(data={"productie": {"default_quantity": 4}})
        self.assertFalse(s.is_valid())

    def test_onbekend_veld_ongeldig_ook_in_een_deel(self) -> None:
        for data in (
            {"productie": {"default_quantity": 4}, "loaded_updated_at": _GELADEN, "x": 1},
            {"productie": {"default_quantity": 4, "x": 1}, "loaded_updated_at": _GELADEN},
        ):
            with self.subTest(data=data):
                self.assertFalse(RecipeOpslaanSerializer(data=data).is_valid())

    def test_leeg_verlies_blijft_als_sleutel_met_none(self) -> None:
        s = RecipeOpslaanSerializer(
            data={"productie": {"production_loss": None}, "loaded_updated_at": _GELADEN}
        )
        self.assertTrue(s.is_valid(), s.errors)
        self.assertIn("production_loss", s.validated_data["productie"])
        self.assertIsNone(s.validated_data["productie"]["production_loss"])
        self.assertNotIn("bake_loss", s.validated_data["productie"])

    def test_leeg_verzoek_ongeldig(self) -> None:
        self.assertFalse(RecipeOpslaanSerializer(data={"loaded_updated_at": _GELADEN}).is_valid())

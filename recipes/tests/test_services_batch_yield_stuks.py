"""Stuksgewicht van een product met een eigen aantal per batch (PLAN_RECEPT_STUK_OF_BATCH)."""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from recipes.models import Recipe
from recipes.services.batch_yield import (
    gebakken_per_batch,
    stuk_uit_gebakken,
    stuksgewicht_per_batch,
)


class StuksgewichtPerBatchTests(MadeFlowTestCase):
    def _recept(self, batch: str | None = "6000.12", aantal: int = 42) -> Recipe:
        # R16f: het stuk volgt uit de batch (batch / verlies / stuks), geen stuksgewicht nodig.
        return Recipe(
            tenant=self.tenant,
            name="Boterkoek",
            batch_g=batch and Decimal(batch),
            default_quantity=aantal,
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )

    def test_leeg_of_gelijk_aantal_geeft_het_gewicht_van_het_recept(self) -> None:
        self.assertEqual(stuksgewicht_per_batch(self._recept(), None), Decimal("142.86"))
        self.assertEqual(stuksgewicht_per_batch(self._recept(), 42), Decimal("142.86"))

    def test_ander_aantal_zelfde_deeg(self) -> None:
        self.assertEqual(stuksgewicht_per_batch(self._recept(), 4), Decimal("1500.03"))
        self.assertEqual(stuksgewicht_per_batch(self._recept("8000", 10), 20), Decimal("400.00"))

    def test_ongeldig_weigert(self) -> None:
        for recept, stuks in (
            (self._recept(None), 4),
            (self._recept(aantal=0), 4),
            (self._recept(), 0),
        ):
            with self.assertRaises(ValueError):
                stuksgewicht_per_batch(recept, stuks)

    def test_batch_met_verlies_deelt_het_verlies_eruit(self) -> None:
        # 1250 g deeg met 20 % bakverlies: 1250 x 0,80 = 1000 g gebakken (exact, 1 / 0,80 = 1,25).
        recept = self._recept("1250", 10)
        recept.bake_loss = Decimal("20")
        self.assertEqual(stuksgewicht_per_batch(recept, None), Decimal("100.00"))
        self.assertEqual(stuksgewicht_per_batch(recept, 3, exact=True), Decimal("333.333333"))

    def test_gebakken_per_batch_en_stuk_uit_gebakken(self) -> None:
        # 1250 g deeg met 20 % bakverlies: 1250 x 0,80 = 1000 g gebakken (exact, 1 / 0,80 = 1,25).
        recept = self._recept("1250", 10)
        recept.bake_loss = Decimal("20")
        self.assertEqual(gebakken_per_batch(recept), Decimal("1000"))
        self.assertIsNone(gebakken_per_batch(self._recept(None)))
        self.assertEqual(stuk_uit_gebakken(Decimal("1000"), 10, None), Decimal("100.00"))
        self.assertEqual(stuk_uit_gebakken(Decimal("1000"), 10, 3), Decimal("333.33"))
        for gebakken, opbrengst, stuks in (
            (None, 10, 2),
            (Decimal("1000"), 0, 2),
            (Decimal("1"), 1, 0),
        ):
            with self.assertRaises(ValueError):
                stuk_uit_gebakken(gebakken, opbrengst, stuks)

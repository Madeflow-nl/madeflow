"""Tests voor de voorraadtelling-service (sourcing C8b-2)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from recipes.models import Ingredient
from sourcing.models import Voorraadtelling
from sourcing.services.voorraad import record_voorraadtelling


class RecordVoorraadtellingTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ingredient = Ingredient.objects.create(
            tenant=self.tenant, name="Bio Bloem", is_organic=True
        )

    def test_kg_wordt_grammen(self) -> None:
        """25 kg telling -> 25000 g (canonieke basis)."""
        telling = record_voorraadtelling(
            tenant=self.tenant, ingredient=self.ingredient, hoeveelheid=Decimal("25"), eenheid="kg"
        )

        self.assertEqual(telling.getelde_hoeveelheid, Decimal("25000"))
        self.assertEqual(telling.tenant, self.tenant)
        self.assertEqual(telling.ingredient, self.ingredient)

    def test_teldatum_default_vandaag(self) -> None:
        """Zonder teldatum = vandaag (FrozenTimeMixin: 2026-05-06)."""
        telling = record_voorraadtelling(
            tenant=self.tenant, ingredient=self.ingredient, hoeveelheid=Decimal("10"), eenheid="kg"
        )

        self.assertEqual(telling.teldatum, date(2026, 5, 6))

    def test_expliciete_teldatum_wordt_bewaard(self) -> None:
        telling = record_voorraadtelling(
            tenant=self.tenant,
            ingredient=self.ingredient,
            hoeveelheid=Decimal("10"),
            eenheid="kg",
            teldatum=date(2026, 5, 1),
        )

        self.assertEqual(telling.teldatum, date(2026, 5, 1))

    def test_fail_closed_toekomstige_teldatum(self) -> None:
        with self.assertRaises(ValueError):
            record_voorraadtelling(
                tenant=self.tenant,
                ingredient=self.ingredient,
                hoeveelheid=Decimal("10"),
                eenheid="kg",
                teldatum=date(2026, 5, 7),
            )

        self.assertEqual(Voorraadtelling.objects.count(), 0)

    def test_reden_bewaard(self) -> None:
        telling = record_voorraadtelling(
            tenant=self.tenant,
            ingredient=self.ingredient,
            hoeveelheid=Decimal("10"),
            eenheid="kg",
            reden="zak gescheurd, restant geschat",
        )

        self.assertEqual(telling.reden, "zak gescheurd, restant geschat")

    def test_fail_closed_niet_massa_eenheid(self) -> None:
        """Vangnet: een niet-massa-eenheid geeft een ValueError, geen verzonnen getal."""
        with self.assertRaises(ValueError):
            record_voorraadtelling(
                tenant=self.tenant,
                ingredient=self.ingredient,
                hoeveelheid=Decimal("10"),
                eenheid="stuks",
            )
        self.assertEqual(Voorraadtelling.objects.count(), 0)

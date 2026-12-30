"""Tests voor de echte-vraag-reconstructie uit de kassa-signalen (B5).

De service (nee-verkopen ophalen + de dag-vraag ophogen) plus de inbouw in
build_baseline: een uitverkocht-dag hoogt de vraag op, een over-dag zonder
nee-verkopen blijft exact, geen data is een no-op. Apart bestand (size-backstop
ADR-0007); matcht de `tests_services*`-glob.
"""

from __future__ import annotations

from datetime import date

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from forecasting.models import Demand
from forecasting.services.baseline import build_baseline
from forecasting.services.demand_reconstruct import (
    lost_sale_uplift_by_day,
    reconstruct_totaal,
)
from forecasting.services.quantile_baseline import MODEL_VERSION_V2
from kassa.models import LostSale
from orders.models.location import PickupLocation


class DemandReconstructServiceTests(TwoTenantTestCase):
    DAG = date(2026, 3, 7)

    def test_uplift_uit_lost_sale(self) -> None:
        LostSale.objects.create(tenant=self.tenant, date=self.DAG, count=5)
        self.assertEqual(lost_sale_uplift_by_day(self.tenant), {self.DAG: 5})

    def test_geen_data_geeft_lege_uplift(self) -> None:
        self.assertEqual(lost_sale_uplift_by_day(self.tenant), {})

    def test_reconstruct_hoogt_de_dag_op(self) -> None:
        self.assertEqual(reconstruct_totaal({self.DAG: 20.0}, {self.DAG: 5}), {self.DAG: 25.0})

    def test_dag_zonder_nee_verkoop_blijft_exact(self) -> None:
        # Een over-dag (geen LostSale) zit niet in de uplift -> ongewijzigd.
        self.assertEqual(reconstruct_totaal({self.DAG: 20.0}, {}), {self.DAG: 20.0})

    def test_tenant_scoping(self) -> None:
        LostSale.objects.create(tenant=self.other_tenant, date=self.DAG, count=5)
        self.assertEqual(lost_sale_uplift_by_day(self.tenant), {})


class BaselineReconstructTests(MadeFlowTestCase):
    """De inbouw: nee-verkopen tillen de voorspelling voor die weekdag op."""

    def setUp(self) -> None:
        super().setUp()
        PickupLocation.objects.create(tenant=self.tenant, name="Winkel", open_days=[6])
        self.zaterdagen = [
            date(2026, 1, 3),
            date(2026, 1, 10),
            date(2026, 1, 17),
            date(2026, 1, 24),
        ]
        Demand.objects.bulk_create(
            Demand(
                tenant=self.tenant,
                date=d,
                segment="particulier",
                product_naam="",
                qty=20,
                source="madeflow",
            )
            for d in self.zaterdagen
        )
        self.target = date(2026, 5, 2)  # toekomstige zaterdag
        self.ref = date(2026, 3, 1)

    def _qty(self) -> float:
        forecasts = build_baseline(
            self.tenant,
            [self.target],
            reference_date=self.ref,
            persist=False,
            model_version=MODEL_VERSION_V2,
        )
        return next(
            f.predicted_qty
            for f in forecasts
            if f.segment == "particulier" and f.date == self.target
        )

    def test_uitverkocht_hoogt_de_voorspelling_op(self) -> None:
        zonder = self._qty()
        LostSale.objects.bulk_create(
            LostSale(tenant=self.tenant, date=d, count=100) for d in self.zaterdagen
        )
        met = self._qty()
        self.assertGreater(met, zonder)

    def test_zonder_kassa_data_ongewijzigd(self) -> None:
        # Geen LostSale -> de reconstructie is een no-op; identiek aan twee keer draaien.
        eerste = self._qty()
        tweede = self._qty()
        self.assertEqual(eerste, tweede)

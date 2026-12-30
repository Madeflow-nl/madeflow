"""De extra uit de matrix opslaan: een service voor beide paden, met logboek.

De extra telt mee in de daglimiet en bepaalt dus wat de webshop verkoopt;
elke echte wijziging komt in het activiteitenlog, een herhaling niet.
"""

from __future__ import annotations

import json
from datetime import date

from core.models import ActivityLog
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from production.models import StockProduction
from production.services.extra_opslaan import zet_extra
from products.models import Product

DAG = date(2026, 5, 13)


class ZetExtraTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.desem = Product.objects.create(name="Desem", tenant=self.tenant)
        self.rogge = Product.objects.create(name="Rogge", tenant=self.tenant)

    def _logs(self) -> list[dict[str, object]]:
        return [
            {"product": log.target_id, **log.changes}
            for log in ActivityLog.objects.filter(
                tenant=self.tenant, action="stock_production_updated"
            ).order_by("pk")
        ]

    def _stand(self) -> dict[int, int]:
        return dict(
            StockProduction.objects.for_tenant(self.tenant)
            .filter(production_date=DAG)
            .values_list("product_id", "quantity")
        )

    def test_nieuwe_extra_wordt_aangemaakt_en_gelogd(self) -> None:
        aangemaakt = zet_extra(self.tenant, DAG, {self.desem.pk: 10}, self.user)
        self.assertEqual(aangemaakt, {self.desem.pk})
        self.assertEqual(self._stand(), {self.desem.pk: 10})
        self.assertEqual(
            self._logs(), [{"product": self.desem.pk, "quantity": {"old": 0, "new": 10}}]
        )

    def test_wijzigen_logt_oud_naar_nieuw(self) -> None:
        zet_extra(self.tenant, DAG, {self.desem.pk: 10}, self.user)
        zet_extra(self.tenant, DAG, {self.desem.pk: 8}, self.user)
        self.assertEqual(self._stand(), {self.desem.pk: 8})
        self.assertEqual(self._logs()[-1]["quantity"], {"old": 10, "new": 8})

    def test_nul_verwijdert_en_logt_de_verwijdering(self) -> None:
        zet_extra(self.tenant, DAG, {self.desem.pk: 10}, self.user)
        zet_extra(self.tenant, DAG, {self.desem.pk: 0}, self.user)
        self.assertEqual(self._stand(), {})
        self.assertEqual(self._logs()[-1]["quantity"], {"old": 10, "new": 0})

    def test_dezelfde_waarde_nog_eens_schrijft_en_logt_niets(self) -> None:
        """De matrix stuurt na elke toets de hele dag; alleen het gewijzigde product logt."""
        zet_extra(self.tenant, DAG, {self.desem.pk: 10, self.rogge.pk: 0}, self.user)
        zet_extra(self.tenant, DAG, {self.desem.pk: 10, self.rogge.pk: 3}, self.user)
        self.assertEqual(
            self._logs(),
            [
                {"product": self.desem.pk, "quantity": {"old": 0, "new": 10}},
                {"product": self.rogge.pk, "quantity": {"old": 0, "new": 3}},
            ],
        )

    def test_boven_de_limiet_mag(self) -> None:
        self.desem.daily_capacity = 5
        self.desem.save(update_fields=["daily_capacity"])
        zet_extra(self.tenant, DAG, {self.desem.pk: 50}, self.user)
        self.assertEqual(self._stand(), {self.desem.pk: 50})


class ZetExtraTenantTests(TwoTenantTestCase):
    def test_product_van_een_andere_bakkerij_weigert_alles(self) -> None:
        eigen = Product.objects.create(name="Desem", tenant=self.tenant)
        vreemd = Product.objects.create(name="Vreemd", tenant=self.other_tenant)
        with self.assertRaises(ValueError):
            zet_extra(self.tenant, DAG, {eigen.pk: 4, vreemd.pk: 9}, self.user)
        self.assertFalse(StockProduction.objects.exists())
        self.assertFalse(ActivityLog.objects.filter(action="stock_production_updated").exists())


class SchrijfpadenTests(MadeFlowTestCase):
    """De dag-API van de matrix en het oude stock/save/-endpoint lopen via de service."""

    def setUp(self) -> None:
        super().setUp()
        self.desem = Product.objects.create(name="Desem", tenant=self.tenant)

    def _post(self, url: str, body: dict[str, object]) -> int:
        resp = self.client.post(url, data=json.dumps(body), content_type="application/json")
        return resp.status_code

    def test_dag_api_logt(self) -> None:
        status = self._post(
            f"/production/api/dag/{DAG.isoformat()}/",
            {"products": [{"product_id": self.desem.pk, "quantity": 7}]},
        )
        self.assertEqual(status, 200)
        log = ActivityLog.objects.get(action="stock_production_updated")
        self.assertEqual(log.changes, {"quantity": {"old": 0, "new": 7}})

    def test_oud_endpoint_logt(self) -> None:
        status = self._post(
            "/production/stock/save/",
            {"product_id": self.desem.pk, "production_date": DAG.isoformat(), "quantity": 7},
        )
        self.assertEqual(status, 200)
        self.assertEqual(ActivityLog.objects.filter(action="stock_production_updated").count(), 1)

    def test_dag_api_met_onbekend_product_geeft_400_en_schrijft_niets(self) -> None:
        status = self._post(
            f"/production/api/dag/{DAG.isoformat()}/",
            {
                "products": [
                    {"product_id": self.desem.pk, "quantity": 7},
                    {"product_id": 999999, "quantity": 1},
                ]
            },
        )
        self.assertEqual(status, 400)
        self.assertFalse(StockProduction.objects.exists())

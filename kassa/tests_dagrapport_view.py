"""Orders › Dagrapport in de kassa, alleen met het recht (PLAN_KASSA_RECHTEN_EN_DAGRAPPORT)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.test import override_settings
from django.utils import timezone

from core.models import TenantStaff
from core.test_base import MadeFlowTestCase
from kassa.services.dagrapport import kassadag_van
from kassa.tests_korting_verkooppaden import _kassier
from orders.models import Order, OrderCreatedVia


@override_settings(ALLOWED_HOSTS=["*"])
class DagrapportViewTests(MadeFlowTestCase):
    kassa_host: str

    def setUp(self) -> None:
        super().setUp()
        self.kassa = _kassier(self, "dagrapport")

    def _recht(self, aan: bool) -> None:
        TenantStaff.objects.filter(tenant=self.tenant, role=TenantStaff.ROLE_CASHIER).update(
            mag_dagrapport=aan
        )

    def _api(self, query: str = "") -> object:
        return self.kassa.get("/api/dagrapport/" + query, HTTP_HOST=self.kassa_host)

    def test_zonder_recht_geen_knop_en_geen_gegevens(self) -> None:
        self._recht(False)
        self.assertEqual(self._api().status_code, 403)  # type: ignore[attr-defined]
        html = self.kassa.get("/", HTTP_HOST=self.kassa_host).content.decode()
        self.assertNotIn('data-orders-go="dagrapport"', html)

    def test_met_recht_knop_en_cijfers_van_vandaag(self) -> None:
        self._recht(True)
        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            created_via=OrderCreatedVia.KASSA,
            order_date=timezone.now(),
            total=Decimal("7.50"),
            payment_method="contant",
        )
        html = self.kassa.get("/", HTTP_HOST=self.kassa_host).content.decode()
        self.assertIn('data-orders-go="dagrapport"', html)
        data = self._api().json()  # type: ignore[attr-defined]
        self.assertEqual((data["bonnen"], data["omzet"]), (1, "7.50"))
        self.assertEqual(data["dag"], kassadag_van(timezone.now()).isoformat())
        self.assertTrue(data["is_vandaag"])

    def test_dag_in_de_toekomst_wordt_vandaag(self) -> None:
        self._recht(True)
        morgen = (kassadag_van(timezone.now()) + timedelta(days=3)).isoformat()
        data = self._api(f"?dag={morgen}").json()  # type: ignore[attr-defined]
        self.assertTrue(data["is_vandaag"])

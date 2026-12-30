"""Brutowinst in de rapportage-API's: velden per product, groep, KPI en grafiek."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from django.core.cache import cache
from django.utils import timezone

from core.test_base import ReportsTimeMixin
from orders.models import Order, OrderLine
from orders.services.rapportage_brutowinst import brutowinst_van_qs
from orders.tests_services_rapportage_brutowinst import _ReceptMixin
from products.models import Product


class BrutowinstApiTests(ReportsTimeMixin, _ReceptMixin):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.brood = self._product(self._recept())
        self.koffie = self._product(None, naam="Koffie")

    def _regel(self, product: Product, prijs: Decimal, aantal: int, days_ago: int = 0) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            order_date=self._fixed_now_minus(days_ago),
            total=prijs * aantal,
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=aantal,
            unit_price=prijs,
            total_price=prijs * aantal,
            total_tax=Decimal("0.00"),
        )

    def _get(self, pad: str) -> dict[str, Any]:
        resp = self.client.get(
            f"/orders/rapportage/api/{pad}/",
            {"period": "week"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(resp.status_code, 200)
        data: dict[str, Any] = json.loads(resp.content)
        return data

    def test_product_api_geeft_winst_en_marge_per_product(self) -> None:
        self._regel(self.brood, Decimal("4.00"), 10)
        self._regel(self.koffie, Decimal("3.00"), 2)
        data = self._get("products")
        per = {i["product_name"]: i for i in data["items"]}
        # De motor rondt de kostprijs per stuk af op centen: 10 x (4,00 - 1,03) = 29,70
        self.assertEqual(per["Brood BW"]["gross_profit"], "29.70")
        self.assertEqual(per["Brood BW"]["gross_margin_pct"], "74.2")
        self.assertIsNone(per["Koffie"]["gross_profit"])
        self.assertEqual(data["cost_coverage_pct"], "87.0")

    def test_kpi_geeft_brutowinst_en_geen_vorige_periode(self) -> None:
        self._regel(self.brood, Decimal("4.00"), 10)
        data = self._get("kpi")
        self.assertEqual(data["gross_profit"], "29.70")
        self.assertEqual(data["gross_margin_pct"], "74.2")
        self.assertFalse(data["has_previous"])
        self.assertEqual(data["profit_trend_direction"], "flat")

    def test_kpi_trend_brutowinst_tegen_vorige_week(self) -> None:
        self._regel(self.brood, Decimal("4.00"), 10)
        self._regel(self.brood, Decimal("4.00"), 5, days_ago=8)
        data = self._get("kpi")
        self.assertTrue(data["has_previous"])
        self.assertEqual(data["profit_trend_direction"], "up")
        self.assertEqual(data["profit_trend_percent"], "100.0")

    def test_grafiek_heeft_brutowinst_per_bucket(self) -> None:
        self._regel(self.brood, Decimal("4.00"), 10)
        items = self._get("chart")["items"]
        self.assertEqual(sum(Decimal(i["gross_profit"]) for i in items), Decimal("29.70"))

    def test_groep_api_geeft_winst(self) -> None:
        self._regel(self.brood, Decimal("4.00"), 10)
        items = self._get("categories")["items"]
        self.assertEqual(items[0]["gross_profit"], "29.70")

    def test_brutowinst_van_qs_groepeert_per_product(self) -> None:
        self._regel(self.brood, Decimal("4.00"), 6)
        self._regel(self.brood, Decimal("4.00"), 4)
        self._regel(self.koffie, Decimal("3.00"), 1)
        b = brutowinst_van_qs(self.tenant, OrderLine.objects.filter(order__tenant=self.tenant))
        self.assertEqual(b.winst, Decimal("29.70"))
        self.assertEqual(b.omzet, Decimal("43.00"))

    def test_grafiek_vult_elke_dag_en_markeert_de_toekomst(self) -> None:
        """Week = 7 dagvakken, ook zonder omzet, zodat de vorige periode ernaast past."""
        self._regel(self.brood, Decimal("4.00"), 10)
        items = self._get("chart")["items"]
        self.assertEqual(len(items), 7)
        self.assertEqual(sum(1 for i in items if Decimal(i["revenue_excl"]) > 0), 1)
        vandaag = timezone.localdate().isoformat()
        for i in items:
            self.assertEqual(i["future"], i["date"] > vandaag)
        met = next(i for i in items if Decimal(i["revenue_excl"]) > 0)
        self.assertEqual(met["costed_revenue"], "40.00")

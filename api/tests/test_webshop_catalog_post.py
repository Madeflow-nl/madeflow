"""Catalogus zonder ?date bij post: voorraadstatus uit de voorraadmuur."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from production.models import StockProduction
from products.models import Product, ProductPrice

VANDAAG = date(2026, 5, 6)


@override_settings(ROOT_URLCONF="shop.urls")
class CatalogusPostTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.voorraad_actief = True
        self.tenant.save(update_fields=["voorraad_actief"])

    def _artikel(self, naam: str, voorraad: int, verberg: bool = False) -> Product:
        product = Product.objects.create(
            tenant=self.tenant,
            name=naam,
            is_active=True,
            vat_category=self.vat_laag,
            houd_voorraad=True,
            hide_when_sold_out=verberg,
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("4.00")
        )
        if voorraad:
            StockProduction.objects.create(
                tenant=self.tenant, product=product, production_date=VANDAAG, quantity=voorraad
            )
        return product

    def _lijst(self) -> tuple[dict[str, Any], int]:
        with CaptureQueriesContext(connection) as ctx:
            response = self.client.get("/api/products/")
        self.assertEqual(response.status_code, 200)
        return {p["name"]: p for p in response.json()}, len(ctx.captured_queries)

    def _zet_post(self, aan: bool = True) -> None:
        self.tenant.bezorgdag_kiezen = not aan
        self.tenant.save(update_fields=["bezorgdag_kiezen"])

    def test_default_geen_availability_zonder_datum(self) -> None:
        self._artikel("Pasta", 0)
        producten, _n = self._lijst()
        self.assertIsNone(producten["Pasta"]["availability"])

    def test_post_toont_uitverkocht_en_verbergt(self) -> None:
        self._artikel("Pasta", 0)
        self._artikel("Rijst", 0, verberg=True)
        self._artikel("Koffie", 5)
        self._zet_post()
        producten, _n = self._lijst()
        self.assertTrue(producten["Pasta"]["availability"]["sold_out"])
        self.assertNotIn("Rijst", producten)
        self.assertEqual(producten["Koffie"]["availability"]["available"], 5)

    def test_extra_queries_vast_bij_3_en_6(self) -> None:
        def delta() -> int:
            self._zet_post(False)
            self._lijst()
            _p, n_dag = self._lijst()
            self._zet_post(True)
            _p, n_post = self._lijst()
            return n_post - n_dag

        for i in range(3):
            self._artikel(f"A{i}", 2)
        bij_drie = delta()
        for i in range(3):
            self._artikel(f"B{i}", 2)
        self.assertEqual(delta(), bij_drie)

"""Eerste besteldag (``available_from``) in catalogus en dagkiezer.

Aanleiding: de kerstnieuwsbrief (15 nov 2026) linkt naar de kerststol, bestelbaar
vanaf 1 december. Zonder dag kon de klant hem in het mandje leggen en daarna een
dag in november kiezen, waarna hij stil verdween. Nu weet de catalogus de eerste
besteldag (de link opent eerst de dagkiezer) en geeft de dagkiezer per rode dag
de reden "te bestellen vanaf" mee.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from django.test import override_settings
from rest_framework.test import APIClient

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import PickupLocation
from orders.services.available_dates import product_availability_for_dates
from products.models import Product, ProductPrice

SHOP_DOMAIN = "testbakkerij.nl"
EERSTE_DAG = date(2026, 12, 1)


@override_settings(ALLOWED_HOSTS=["*"], RATELIMIT_ENABLE=False)
class EersteBesteldagTests(FrozenTimeMixin, MadeFlowTestCase):
    FIXED_NOW = datetime(2026, 11, 16, 9, 0, 0)  # maandag, ruim voor 1 december

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = SHOP_DOMAIN
        self.tenant.save(update_fields=["domain"])
        PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", is_active=True, open_days=[]
        )
        self.api = APIClient()
        self.stol = self._product("Kerststol groot", available_from=EERSTE_DAG)
        self.brood = self._product("Zondagsbrood", available_from=None)

    def _product(self, name: str, *, available_from: date | None) -> Product:
        product = Product.objects.create(
            tenant=self.tenant,
            name=name,
            is_active=True,
            vat_category=self.vat_laag,
            available_from=available_from,
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("15.00")
        )
        return product

    def _catalogus(self) -> dict[int, dict[str, Any]]:
        resp = self.api.get("/api/products/", HTTP_HOST=SHOP_DOMAIN)
        self.assertEqual(resp.status_code, 200)
        return {p["id"]: p for p in resp.json()}

    def _dagen(self, products: str) -> dict[str, Any]:
        resp = self.api.get("/api/available-dates/", {"products": products}, HTTP_HOST=SHOP_DOMAIN)
        self.assertEqual(resp.status_code, 200)
        data: dict[str, Any] = resp.data
        return data

    def test_catalogus_geeft_eerste_besteldag(self) -> None:
        lijst = self._catalogus()
        self.assertEqual(lijst[self.stol.pk]["available_from"], "2026-12-01")
        self.assertIsNone(lijst[self.brood.pk]["available_from"])

    def test_dagkiezer_blokkeert_dagen_voor_de_eerste_besteldag(self) -> None:
        data = self._dagen(str(self.stol.pk))
        groen = [d["date"] for d in data["available_dates"]]
        self.assertTrue(groen)
        self.assertGreaterEqual(min(groen), "2026-12-01")

    def test_rode_dag_draagt_de_eerste_besteldag(self) -> None:
        data = self._dagen(str(self.stol.pk))
        november = [b for b in data["product_blocks"] if b["date"] < "2026-12-01"]
        self.assertTrue(november, "verwacht rode dagen in november")
        self.assertEqual(november[0]["products"][0]["available_from"], "2026-12-01")
        regel = {c["product_id"]: c for c in data["cart_products"]}[self.stol.pk]
        self.assertEqual(regel["available_from"], "2026-12-01")

    def test_variant_erft_de_eerste_besteldag(self) -> None:
        variant = Product.objects.create(
            tenant=self.tenant, name="Kerststol in doos", is_active=True, parent=self.stol
        )
        result = product_availability_for_dates(
            products=[variant],
            candidate_dates=[date(2026, 11, 20), date(2026, 12, 3)],
            cutoff_time=None,
            order_cutoff_days=0,
            now=datetime(2026, 11, 16, 9, 0),
        )
        self.assertEqual(result.available_dates, [date(2026, 12, 3)])
        self.assertEqual(result.blocks_by_date[date(2026, 11, 20)][0].available_from, EERSTE_DAG)
        self.assertEqual(result.product_conflicts[0].available_from, EERSTE_DAG)

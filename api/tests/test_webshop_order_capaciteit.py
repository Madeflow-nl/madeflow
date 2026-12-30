"""Weigering bij een volle dag: de webshop hoort welke mandje-producten het raakt.

Zie ``docs/features/uitverkocht-duidelijk.md``. De endpoint-tests draaien door de
echte cap-motor (een deegpot van 10 kg, broden van 1 kg), zodat de koppeling
tussen ``pool_shortages`` en de webshop-vorm bewezen is en niet nagebootst. De
helper zelf: ``orders/tests_services_capacity_webshop.py``.
"""

from __future__ import annotations

import datetime
import json
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.utils import timezone

from api.tests._base import OrderCreateEndpointTestBase
from core.test_base import FrozenTimeMixin
from orders.models import Order, OrderLine
from products.models import DoughPool, DoughPoolMember, Product, ProductPrice

URL = "/api/orders/"
DAG = datetime.date(2026, 5, 13)  # woensdag, een week na FrozenTimeMixin.FIXED_NOW
POTNAAM = "Wit basisdeeg"


def _bakschema() -> dict[str, object]:
    schema: dict[str, object] = {
        str(i): {"bakes": False, "kilos": "0", "serves": []} for i in range(1, 8)
    }
    schema["3"] = {"bakes": True, "kilos": "10.000", "serves": [3]}
    return schema


@patch("api.views.webshop_order.verify_turnstile", return_value=True)
class WeigeringNoemtMandjeProductenTests(FrozenTimeMixin, OrderCreateEndpointTestBase):
    """Pot van 10 kg op woensdag, twee broden van elk 1000 gram deeg."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.tenant.dough_pool_enabled = True
        self.tenant.save(update_fields=["dough_pool_enabled"])
        self.pool = DoughPool.objects.create(
            name=POTNAAM, tenant=self.tenant, bake_schedule=_bakschema()
        )
        self.desem = self._lid("Desembrood")
        self.pistolet = self._lid("Pistolet")

    def _lid(self, naam: str) -> Product:
        product = Product.objects.create(
            tenant=self.tenant, name=naam, is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(product=product, category=self.retail, price=Decimal("5.00"))
        DoughPoolMember.objects.create(
            pool=self.pool,
            product=product,
            tenant=self.tenant,
            manual_dough_grams=Decimal("1000.00"),
        )
        return product

    def _al_besteld(self, product: Product, aantal: int) -> None:
        eerder = Order.objects.create(
            tenant=self.tenant,
            customer=self.existing_customer,
            pickup_date=DAG,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )
        OrderLine.objects.create(
            order=eerder,
            product=product,
            quantity=aantal,
            unit_price=Decimal("5.00"),
            total_price=Decimal("0.00"),
        )

    def _bestel(self, *regels: tuple[Product, int]) -> Any:
        data = self._pickup_order_data()
        data["pickup_date"] = DAG.isoformat()
        data["lines"] = [{"product_id": p.pk, "quantity": n} for p, n in regels]
        resp = self.client.post(URL, data, format="json")
        self.assertEqual(resp.status_code, 400, resp.content)
        return resp

    def test_product_op(self, _t: MagicMock) -> None:
        self._al_besteld(self.desem, 10)
        resp = self._bestel((self.desem, 2))
        body = resp.json()
        self.assertEqual(body["error"], "Bestelling niet mogelijk: Desembrood - uitverkocht.")
        self.assertEqual(
            body["capacity_problems"],
            [
                {
                    "soort": "op",
                    "producten": [{"id": self.desem.pk, "naam": "Desembrood"}],
                    "dag": "2026-05-13",
                    "nog": 0,
                    "gevraagd": 2,
                }
            ],
        )
        self.assertNotIn(POTNAAM, resp.content.decode())
        self.assertNotIn("kilo", resp.content.decode())

    def test_product_deels(self, _t: MagicMock) -> None:
        self._al_besteld(self.desem, 9)
        resp = self._bestel((self.desem, 2))
        body = resp.json()
        self.assertEqual(
            body["error"],
            "Bestelling niet mogelijk: Desembrood - nog 1 beschikbaar (gevraagd: 2).",
        )
        [probleem] = body["capacity_problems"]
        self.assertEqual(probleem["soort"], "deels")
        self.assertEqual((probleem["nog"], probleem["gevraagd"]), (1, 2))
        self.assertNotIn(POTNAAM, resp.content.decode())

    def test_pot_tekort_noemt_beide_mandje_producten(self, _t: MagicMock) -> None:
        """6 + 6 is 12 kg in een bak van 10: elk past apart, samen niet."""
        resp = self._bestel((self.desem, 6), (self.pistolet, 6))
        [probleem] = resp.json()["capacity_problems"]
        self.assertEqual(probleem["soort"], "samen")
        self.assertEqual(
            probleem["producten"],
            [
                {"id": self.desem.pk, "naam": "Desembrood"},
                {"id": self.pistolet.pk, "naam": "Pistolet"},
            ],
        )
        self.assertEqual(probleem["gevraagd"], 12)

    def test_pot_tekort_lekt_nergens_potnaam_of_kilos(self, _t: MagicMock) -> None:
        """Klant krijgt nooit een deegmelding, ook niet in ``error``."""
        resp = self._bestel((self.desem, 6), (self.pistolet, 6))
        tekst = json.dumps(resp.json())
        for verboden in (POTNAAM, "deeg", "kg", "kilo", "pool"):
            self.assertNotIn(verboden, tekst)

    def test_error_noemt_bij_pot_tekort_de_producten(self, _t: MagicMock) -> None:
        resp = self._bestel((self.desem, 6), (self.pistolet, 6))
        self.assertEqual(
            resp.json()["error"],
            "Bestelling niet mogelijk: Desembrood en Pistolet - uitverkocht bij deze "
            "aantallen, minder kan wel.",
        )

    def test_lege_bak_zegt_niet_minder_kan_wel(self, _t: MagicMock) -> None:
        """Bak helemaal op: elk product is zelf op, de pot-zin zou tegenspreken."""
        self._al_besteld(self.desem, 10)
        resp = self._bestel((self.desem, 1), (self.pistolet, 1))
        body = resp.json()
        self.assertEqual(
            body["error"],
            "Bestelling niet mogelijk: Desembrood - uitverkocht. Pistolet - uitverkocht.",
        )
        self.assertEqual([p["soort"] for p in body["capacity_problems"]], ["op", "op"])

    def test_bijna_lege_bak_houdt_de_pot_zin(self, _t: MagicMock) -> None:
        """Nog 1 kg: een van de twee kan nog, dus minder kan wel."""
        self._al_besteld(self.desem, 9)
        resp = self._bestel((self.desem, 1), (self.pistolet, 1))
        self.assertEqual([p["soort"] for p in resp.json()["capacity_problems"]], ["samen"])

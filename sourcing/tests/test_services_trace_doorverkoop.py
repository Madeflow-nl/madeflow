"""Trace vooruit: een verkochte zak meel (grondstof zonder recept) staat bij de levering."""

from __future__ import annotations

from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order
from production.models import StockProduction
from products.models import Product
from sourcing.services.trace import trace_vooruit
from sourcing.tests.test_services_trace import TraceTestMixin


class TraceVooruitDoorverkoopTests(TraceTestMixin, FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self._bouw_bio_product()
        self.brood = self.product
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Testmeel 20 kg",
            sku="TM20",
            is_active=True,
            weight_grams=20000,
            biologisch=True,
            vat_category=self.vat_laag,
            massabalans_ingredient=self.bloem,
        )

    def _producten(self) -> dict[int, int]:
        levering = self._levering(date(2026, 5, 1))
        result = trace_vooruit(self.tenant, levering)
        bloem = next(i for i in result.ingredienten if i.ingredient_id == self.bloem.id)
        return {p.product_id: p.aantal for p in bloem.producten}

    def test_verkochte_zak_staat_bij_de_levering(self) -> None:
        self._productie(date(2026, 5, 5), qty=2)
        # Een zak telt op de dag dat hij het huis uit gaat (hier: afgerond op 5 mei).
        vertrek = datetime.combine(date(2026, 5, 5), time(12), tzinfo=ZoneInfo("Europe/Amsterdam"))
        Order.objects.filter(tenant=self.tenant).update(order_date=vertrek, completed_at=vertrek)

        self.assertEqual(self._producten(), {self.product.id: 2})

    def test_winkelvoorraad_van_een_zak_telt_niet(self) -> None:
        StockProduction.objects.create(
            tenant=self.tenant, product=self.product, production_date=date(2026, 5, 5), quantity=4
        )

        self.assertEqual(self._producten(), {})

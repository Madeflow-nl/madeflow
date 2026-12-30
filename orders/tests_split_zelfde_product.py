"""Splitsen met twee regels van hetzelfde product (bv. gesneden en ongesneden).

De laatste deelbestelling krijgt het restant per ouderregel, niet per product: anders
trekt de ene regel de bedragen van de andere af en klopt het geld per kind niet.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from customers.models import Customer
from orders.models import Order, OrderLine, PickupLocation
from orders.services.order_split import OrderSplitService
from products.models import PriceCategory, Product


class SplitZelfdeProductTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", type="shop", is_active=True
        )
        self.brood = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BROOD-01",
            is_active=True,
            vat_category=self.vat_laag,
        )
        wholesale, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="wholesale",
            defaults={"name": "Wholesale", "display_incl_vat": False},
        )
        customer = Customer.objects.create(
            tenant=self.tenant,
            name="Zakelijk",
            email="zakelijk@example.com",
            price_category=wholesale,
        )
        # Gesneden 2x 4,00 = 8,00 excl en ongesneden 6x 3,00 = 18,00 excl, 9% btw.
        self.parent = Order.objects.create(
            tenant=self.tenant,
            customer=customer,
            status="processing",
            order_date=timezone.now(),
            pickup_date=date(2026, 5, 7),
            pickup_location=location,
            total=Decimal("28.34"),
            total_tax=Decimal("2.34"),
            payment_method="mollie",
        )
        self.gesneden = OrderLine.objects.create(
            order=self.parent,
            product=self.brood,
            quantity=2,
            unit_price=Decimal("4.00"),
            total_price=Decimal("8.00"),
            total_tax=Decimal("0.72"),
            tax_rate=Decimal("0.0900"),
        )
        self.ongesneden = OrderLine.objects.create(
            order=self.parent,
            product=self.brood,
            quantity=6,
            unit_price=Decimal("3.00"),
            total_price=Decimal("18.00"),
            total_tax=Decimal("1.62"),
            tax_rate=Decimal("0.0900"),
        )

    def split(self, allocations: dict[int, dict[str, int]], count: int) -> list[Order]:
        # De validatie kijkt naar de echte klok (date.today()); een vaste verre datum
        # blijft altijd in de toekomst en maakt de test klokonafhankelijk.
        dates: dict[str, str | None] = {str(i + 1): "2099-05-07" for i in range(count)}
        result = OrderSplitService().execute_split(
            order=self.parent,
            child_count=count,
            allocations=allocations,
            child_pickup_dates=dates,
            actor=self.user,
        )
        self.assertTrue(result["split_ok"], result)
        self.parent.refresh_from_db()
        return list(Order.objects.filter(split_parent=self.parent).order_by("pk"))

    def assert_geld_klopt(self, children: list[Order], verwacht: list[list[str]]) -> None:
        for child, bedragen in zip(children, verwacht, strict=True):
            regels = list(child.lines.order_by("unit_price"))
            self.assertEqual([str(r.total_price) for r in regels], bedragen, child.pk)
            for regel in regels:
                self.assertGreaterEqual(regel.total_price, Decimal("0.00"))
        for ouder in (self.gesneden, self.ongesneden):
            kind = OrderLine.objects.filter(
                order__split_parent=self.parent, unit_price=ouder.unit_price
            )
            self.assertEqual(sum(r.total_price for r in kind), ouder.total_price)
            self.assertEqual(sum(r.total_tax for r in kind), ouder.total_tax)
        self.assertEqual(sum(c.total for c in children), self.parent.total)
        self.assertEqual(sum(c.total_tax for c in children), self.parent.total_tax)

    def test_twee_delen_laatste_kind_krijgt_eigen_restant(self) -> None:
        children = self.split(
            {self.gesneden.id: {"1": 1, "2": 1}, self.ongesneden.id: {"1": 3, "2": 3}}, 2
        )
        self.assert_geld_klopt(children, [["9.00", "4.00"], ["9.00", "4.00"]])

    def test_drie_delen_ongelijk_verdeeld(self) -> None:
        children = self.split(
            {
                self.gesneden.id: {"1": 1, "2": 0, "3": 1},
                self.ongesneden.id: {"1": 1, "2": 2, "3": 3},
            },
            3,
        )
        self.assert_geld_klopt(children, [["3.00", "4.00"], ["6.00"], ["9.00", "4.00"]])

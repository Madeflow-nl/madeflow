"""Shop-services lezen keuzes via de koppeling (PLAN_KEUZELIJSTEN COMMIT_08, ADR-0025)."""

from __future__ import annotations

from decimal import Decimal

from django.utils import timezone

from orders.models import Order, OrderLine
from products.models import Keuzelijst, ProductKeuzelijst, ProductOption
from shop.services.reorder import build_cart_items_from_order
from shop.tests_services_boeklink import _BoekFixture


class GedeeldeKeuzeInShopTests(_BoekFixture):
    def setUp(self) -> None:
        super().setUp()
        self.tweede.delete()
        self.personen = Keuzelijst.objects.create(tenant=self.tenant, naam="Personen")
        self.extra = ProductOption.objects.create(
            lijst=self.personen, name="Tweede persoon", price_adjustment=Decimal("229.36")
        )
        ProductKeuzelijst.objects.for_tenant(self.tenant).filter(product=self.workshop).delete()
        ProductKeuzelijst.objects.create(
            tenant=self.tenant, product=self.workshop, lijst=self.personen, max=1
        )

    def test_boeklink_met_gedeelde_keuze(self) -> None:
        cart = self._cart(self.workshop.pk, [self.extra.pk])
        assert cart is not None
        self.assertEqual(cart["selected_option_ids"], [self.extra.pk])
        self.assertEqual(cart["options_total"], "250.00")

    def test_boeklink_negeert_keuze_van_niet_gekoppelde_lijst(self) -> None:
        los = Keuzelijst.objects.create(tenant=self.tenant, naam="Los")
        vreemd = ProductOption.objects.create(lijst=los, name="Los")
        cart = self._cart(self.workshop.pk, [vreemd.pk])
        assert cart is not None
        self.assertEqual(cart["selected_option_ids"], [])

    def test_herbestellen_telt_aantal_mee(self) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            total_tax=Decimal("0.90"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.brood,
            quantity=1,
            unit_price=Decimal("5.13"),
            total_price=Decimal("5.13"),
            total_tax=Decimal("0.42"),
            tax_rate=Decimal("0.0900"),
            selected_options=[
                {"id": str(self.extra.pk), "name": "Pistache", "price": "0.50", "aantal": 2}
            ],
        )
        items, _overgeslagen = build_cart_items_from_order(order)
        self.assertEqual(items[0]["options_total"], "1.00")

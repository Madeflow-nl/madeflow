"""Wie heeft dit product besteld: de uitklap-rij in de dag-quickview.

De som van de lijst moet gelijk zijn aan Besteld in de matrix, dus dezelfde
scope (``relevant_production_order_lines`` op productiedag).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from customers.models import Customer
from orders.models import Order, OrderLine
from production.services import get_production_context
from production.services.bestellers import bestellers_voor
from products.models import Product

DAG = date(2026, 5, 13)


class _OrderMaker:
    def _order(
        self, klant: Customer, regels: list[tuple[Product, int]], status: str = "processing"
    ) -> Order:
        order = Order.objects.create(
            tenant=klant.tenant,
            customer=klant,
            pickup_date=DAG,
            production_date=DAG,
            status=status,
            fulfilment_type="pickup",
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )
        for product, aantal in regels:
            OrderLine.objects.create(
                order=order,
                product=product,
                quantity=aantal,
                unit_price=Decimal("1.00"),
                total_price=Decimal("1.00") * aantal,
                tax_rate=Decimal("0.09"),
                total_tax=Decimal("0.09") * aantal,
            )
        return order


class BestellersTests(_OrderMaker, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.desem = Product.objects.create(name="Desem", tenant=self.tenant, is_active=True)
        self.half = Product.objects.create(
            name="Desem half", tenant=self.tenant, is_active=True, parent=self.desem
        )
        self.anna = Customer.objects.create(tenant=self.tenant, name="Anna", email="a@x.nl")
        self.zus = Customer.objects.create(
            tenant=self.tenant, name="Piet", company_name="Bakkerij Zus", email="z@x.nl"
        )
        self.o_anna = self._order(self.anna, [(self.desem, 3), (self.desem, 2), (self.half, 4)])
        self.o_zus = self._order(self.zus, [(self.desem, 10)])

    def test_per_order_opgeteld_en_op_klantnaam(self) -> None:
        lijst = bestellers_voor(self.tenant, self.desem, DAG)
        self.assertEqual(
            [(b.klant, b.aantal, b.order_id) for b in lijst],
            [("Anna", 5, self.o_anna.pk), ("Bakkerij Zus", 10, self.o_zus.pk)],
        )
        self.assertEqual(lijst[0].status_label, "In behandeling")

    def test_som_is_besteld_uit_de_productiecontext(self) -> None:
        ctx = get_production_context(self.tenant, DAG, DAG)
        besteld = {
            p.product_id: p.per_day[DAG].order_qty for cat in ctx.categories for p in cat.products
        }
        for product in (self.desem, self.half):
            som = sum(b.aantal for b in bestellers_voor(self.tenant, product, DAG))
            self.assertEqual(som, besteld[product.pk], product.name)

    def test_variant_heeft_zijn_eigen_lijst(self) -> None:
        lijst = bestellers_voor(self.tenant, self.half, DAG)
        self.assertEqual([(b.klant, b.aantal) for b in lijst], [("Anna", 4)])

    def test_geannuleerde_order_staat_er_niet_in(self) -> None:
        self._order(self.anna, [(self.desem, 7)], status="cancelled")
        self.assertEqual(sum(b.aantal for b in bestellers_voor(self.tenant, self.desem, DAG)), 15)

    def test_split_parent_niet_wel_de_kinderen(self) -> None:
        ouder = self._order(self.anna, [(self.desem, 6)])
        ouder.is_split_parent = True
        ouder.save(update_fields=["is_split_parent"])
        kind = self._order(self.anna, [(self.desem, 6)])
        ids = [b.order_id for b in bestellers_voor(self.tenant, self.desem, DAG)]
        self.assertNotIn(ouder.pk, ids)
        self.assertIn(kind.pk, ids)

    def test_een_query_ongeacht_het_aantal_orders(self) -> None:
        for _ in range(5):
            self._order(self.anna, [(self.desem, 1)])
        with self.assertNumQueries(1):
            bestellers_voor(self.tenant, self.desem, DAG)


class BestellersEndpointTests(_OrderMaker, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.desem = Product.objects.create(name="Desem", tenant=self.tenant, is_active=True)
        self._order(self.customer, [(self.desem, 3)])

    def _url(self, pk: int, dag: str = DAG.isoformat()) -> str:
        return f"/production/api/dag/{dag}/product/{pk}/bestellers/"

    def test_geeft_de_lijst_en_het_totaal(self) -> None:
        data = self.client.get(self._url(self.desem.pk)).json()
        self.assertEqual(data["totaal"], 3)
        self.assertEqual(data["bestellers"][0]["klant"], "Test Klant")

    def test_product_van_een_andere_bakkerij_geeft_404(self) -> None:
        vreemd = Product.objects.create(name="Vreemd", tenant=self.other_tenant, is_active=True)
        self.assertEqual(self.client.get(self._url(vreemd.pk)).status_code, 404)

    def test_ongeldige_datum_geeft_400(self) -> None:
        self.assertEqual(self.client.get(self._url(self.desem.pk, "13-05-2026")).status_code, 400)

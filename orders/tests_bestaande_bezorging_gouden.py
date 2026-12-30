"""Gouden test: de bestaande bezorgsituatie merkt niets van verzenden per post.

Draai deze test bij elke commit van fase A en B (docs/features/verzenden-per-post.md).
Twee vormen die op prod bestaan (5 okt 2026): een horeca-bezorgorder met dag, en een
B2B-bezorgorder zonder ``delivery_date`` maar met ``production_date``.
"""

from __future__ import annotations

from datetime import date, time
from decimal import Decimal

from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, OrderCreatedVia, OrderLine
from orders.services.invoice_service import create_invoice_for_order
from orders.services.order_create import OrderLineInput, create_order
from orders.services.pakbon_batch import pakbon_orders_voor_dag
from production.services import get_order_quantities
from products.models import PriceCategory, Product, ProductPrice

DAG = date(2026, 5, 15)  # vrijdag
ADRES = {
    "shipping_name": "Cafe de Hoek",
    "shipping_address_1": "Marktplein 3",
    "shipping_postcode": "1234AB",
    "shipping_city": "Ergens",
    "shipping_country": "NL",
}


class BestaandeBezorgingGoudenTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.cutoff_time = time(18, 0)
        self.tenant.order_cutoff_days = 1
        self.tenant.production_lead_days = 1
        self.tenant.kvk_number = "12345678"
        self.tenant.btw_number = "NL123456789B01"
        self.tenant.iban = "NL91ABNA0417164300"
        self.tenant.save()
        self.horeca = PriceCategory.objects.create(
            tenant=self.tenant, name="Horeca", slug="horeca", display_incl_vat=False
        )
        self.brood = Product.objects.create(
            tenant=self.tenant, name="Desem", is_active=True, vat_category=self.vat_laag
        )
        self.verzend = Product.objects.create(
            tenant=self.tenant,
            name="Verzendkosten",
            is_active=True,
            is_shipping_fee=True,
            vat_category=self.vat_laag,
        )
        for product, prijs in ((self.brood, "4.50"), (self.verzend, "2.293578")):
            ProductPrice.objects.create(product=product, category=self.horeca, price=Decimal(prijs))

    def _horeca_order(self) -> Order:
        order, _token = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=self.brood.pk, quantity=10)],
            fulfilment_type="delivery",
            payment_method="cod",
            tenant=self.tenant,
            price_category_slug="horeca",
            delivery_date=DAG,
            shipping_address=ADRES,
            created_via=OrderCreatedVia.WEBSHOP,
        )
        return order

    def _b2b_zonder_bezorgdag(self) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            fulfilment_type="delivery",
            status="processing",
            order_date=timezone.now(),
            production_date=DAG,
            total=Decimal("49.05"),
            total_tax=Decimal("4.05"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.brood,
            quantity=10,
            unit_price=Decimal("4.50"),
            total_price=Decimal("45.00"),
            tax_rate=Decimal("0.09"),
            total_tax=Decimal("4.05"),
        )
        return order

    def test_horeca_met_dag_ongewijzigd(self) -> None:
        order = self._horeca_order()
        self.assertEqual(order.delivery_date, DAG)
        self.assertEqual(order.production_date, date(2026, 5, 14))
        self.assertEqual(order.shipping_method, "")
        self.assertIsNone(order.shipping_street)
        self.assertEqual(order.total, Decimal("51.55"))
        self.assertEqual(order.lines.count(), 2)

    def test_horeca_ook_als_webshop_op_post_staat(self) -> None:
        """Besluit 3: horeca houdt dag kiezen via de categorie, ook als de webshop post doet."""
        self.tenant.bezorgdag_kiezen = False
        self.tenant.save(update_fields=["bezorgdag_kiezen"])
        self.horeca.bezorgdag_kiezen = True
        self.horeca.save(update_fields=["bezorgdag_kiezen"])
        order = self._horeca_order()
        self.assertEqual(order.delivery_date, DAG)
        self.assertEqual(order.shipping_method, "")
        self.assertEqual(order.total, Decimal("51.55"))

    def test_b2b_zonder_bezorgdag_ongewijzigd(self) -> None:
        order = self._b2b_zonder_bezorgdag()
        aantallen = {
            r["product_id"]: r["order_qty"] for r in get_order_quantities(self.tenant, DAG)
        }
        self.assertEqual(aantallen.get(self.brood.pk), 10)
        # Bestaand gat (buiten scope, apart gelogd): zonder delivery_date geen pakbon.
        self.assertNotIn(order, list(pakbon_orders_voor_dag(self.tenant, DAG)))
        factuur = create_invoice_for_order(order, self.tenant)
        self.assertEqual(factuur.total_incl_vat, order.total)
        self.assertEqual(order.shipping_method, "")
        self.assertIsNone(order.shipping_house_number)

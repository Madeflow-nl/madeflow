"""Een gefactureerde bestelling heeft vaste regels, ook vóór het afhalen.

Een webshopbestelling met factuur (Mollie betaald, ``wants_invoice``) staat nog op
``processing`` tot het afhalen. Regels wijzigen zou de bestelling laten afwijken van
de verstuurde factuur en de boekhouding. Kassa (+/-, kruisje, upsell) en backoffice
lopen allemaal via ``can_edit_lines``. Zie ``docs/features/kassa-upsell-gefactureerd.md``.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Invoice, Order, OrderLine, PickupLocation
from orders.services.order_edit import (
    INVOICED_LINES_LOCKED,
    OrderEditNotAllowed,
    OrderEditService,
)
from products.models import Product, ProductPrice


class GefactureerdeRegelsVastTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("7.00")
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=timezone.localdate(),
            pickup_location=location,
            status="processing",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("7.00"),
        )
        self.line = OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("6.42"),
            total_price=Decimal("6.42"),
            total_tax=Decimal("0.58"),
            tax_rate=Decimal("0.09"),
        )

    def _factureer(self) -> None:
        self.order.invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="KRS-TEST-0111",
            invoice_date=date.today(),
            due_date=date.today(),
            total_excl_vat=Decimal("6.42"),
            total_vat=Decimal("0.58"),
            total_incl_vat=Decimal("7.00"),
        )
        self.order.save(update_fields=["invoice"])

    def test_zonder_factuur_bewerkbaar(self) -> None:
        self.assertTrue(OrderEditService.can_edit_lines(self.order))

    def test_met_factuur_niet_bewerkbaar(self) -> None:
        self._factureer()
        self.assertFalse(OrderEditService.can_edit_lines(self.order))

    def test_aantal_wijzigen_weigert_met_duidelijke_melding(self) -> None:
        self._factureer()
        with self.assertRaisesMessage(OrderEditNotAllowed, INVOICED_LINES_LOCKED):
            OrderEditService().update_order_lines(
                self.order, [{"line_id": self.line.pk, "quantity": 3}]
            )
        self.line.refresh_from_db()
        self.assertEqual(self.line.quantity, 1)

    def test_artikel_toevoegen_weigert(self) -> None:
        self._factureer()
        with self.assertRaisesMessage(OrderEditNotAllowed, INVOICED_LINES_LOCKED):
            OrderEditService().add_order_line(self.order, self.product.pk, 1)
        self.assertEqual(self.order.lines.count(), 1)

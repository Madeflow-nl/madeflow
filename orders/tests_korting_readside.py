"""COMMIT_5 end-to-end: per-klant korting landt exact 1x in de read-side.

Korting bevriest in `OrderLine.unit_price` (COMMIT_3). De read-side leest die
opgeslagen prijs en kort NIET opnieuw:
- mail: `notifications.context._helpers._build_order_lines`
- factuur-PDF + accounting-CSV: `orders.services.invoice_service._build_line_items_snapshot`
  (vult `Invoice.line_items`, dat de PDF en de journaal-CSV consumeren).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase
from orders.models import PickupLocation
from orders.services.order_create import OrderLineInput, create_order
from products.models import PriceCategory, Product, ProductPrice


class KortingReadSideTests(MadeFlowTestCase):
    """Order voor 5%-korting-klant: read-side toont de gekorte prijs, 1x."""

    def setUp(self) -> None:
        super().setUp()
        self.wholesale = PriceCategory.objects.create(
            tenant=self.tenant, slug="wholesale", name="Wholesale", display_incl_vat=False
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR-RS",
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.wholesale, price=Decimal("4.00")
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )
        user = User.objects.create(username="rs@klant.nl", email="rs@klant.nl")
        self.customer.email = "rs@klant.nl"
        self.customer.price_category = self.wholesale
        self.customer.save(update_fields=["email", "price_category"])
        self.account = CustomerAccount.objects.create(
            user=user, customer=self.customer, tenant=self.tenant, discount_percentage=Decimal("5")
        )
        self.order, _ = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=self.product.pk, quantity=1)],
            fulfilment_type="pickup",
            payment_method="cod",
            price_category_slug="wholesale",
            pickup_date=date(2026, 2, 15),
            pickup_location=self.location,
            tenant=self.tenant,
            account=self.account,
        )

    def test_order_line_unit_price_is_discounted(self) -> None:
        line = self.order.lines.get(product=self.product)
        # 4.00 -5% = 3.80 bevroren in unit_price (niet 4.00 vol, niet 3.61 dubbel).
        self.assertEqual(line.unit_price, Decimal("3.80"))

    def test_mail_line_shows_discounted_price_once(self) -> None:
        from notifications.context._helpers import _build_order_lines, _format_price

        lines = _build_order_lines(self.order)
        line = next(item for item in lines if item["product_name"] == "Brood")
        self.assertEqual(line["unit_price"], _format_price(Decimal("3.80")))
        self.assertNotEqual(line["unit_price"], _format_price(Decimal("4.00")))  # niet vol
        self.assertNotEqual(line["unit_price"], _format_price(Decimal("3.61")))  # niet dubbel

    def test_invoice_snapshot_shows_discounted_price_once(self) -> None:
        from orders.services.invoice_service import _build_line_items_snapshot

        items = _build_line_items_snapshot([self.order])
        line = next(item for item in items if item.get("product_name") == "Brood")
        # Snapshot uit OrderLine.unit_price -> "3.80"; PDF en journaal-CSV lezen dit.
        self.assertEqual(line["unit_price"], "3.80")

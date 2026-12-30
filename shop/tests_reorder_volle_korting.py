"""Bestel opnieuw bij 100% korting: ook tekst-toeslag en opties gratis in het mandje.

Gratis is gratis (``pricing.services.tekst_toeslag`` / ``volle_korting``): het mandje uit
"Bestel opnieuw" rekent zoals de checkout, zodat de klant "Niets te betalen" ziet. Onder
100% blijft het mandje zoals het was. Ook via de bestellingenlijst (``price_lookup``).
"""

from __future__ import annotations

from decimal import Decimal

from django.contrib.auth.models import User
from django.utils import timezone

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine
from products.models import Product, ProductPrice
from shop.services.reorder import build_cart_items_from_order


class ReorderVolleKortingTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.account = CustomerAccount.objects.create(
            user=User.objects.create(username="vol-reorder@k.nl", email="vol-reorder@k.nl"),
            customer=self.customer,
            tenant=self.tenant,
            discount_percentage=Decimal("100"),
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Taart",
            vat_category=self.vat_laag,
            is_active=True,
            allows_custom_text=True,
            custom_text_fee=Decimal("2.50"),
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("10.00")
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("15.00"),
        )
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("12.50"),
            total_price=Decimal("12.50"),
            total_tax=Decimal("1.03"),
            tax_rate=Decimal("0.0900"),
            selected_options=[{"id": "7", "name": "Extra room", "price": "2.18"}],
            custom_text="Voor Els",
        )

    def test_volle_korting_maakt_mandje_nul(self) -> None:
        items, _ = build_cart_items_from_order(self.order)
        item = items[0]
        self.assertEqual(item["price"], "0.00")
        self.assertEqual(item["custom_text_fee"], "0.00")
        self.assertEqual(item["options_total"], "0.00")
        self.assertEqual(item["custom_text"], "Voor Els")

    def test_bestellingenlijst_met_price_lookup_rekent_ook_nul(self) -> None:
        items, _ = build_cart_items_from_order(
            self.order, price_lookup={self.product.pk: Decimal("0")}, account=self.account
        )
        self.assertEqual(items[0]["custom_text_fee"], "0.00")
        self.assertEqual(items[0]["options_total"], "0.00")

    def test_onder_volle_korting_blijft_het_mandje_ongewijzigd(self) -> None:
        self.account.discount_percentage = Decimal("50")
        self.account.save(update_fields=["discount_percentage"])
        self.customer.refresh_from_db()
        items, _ = build_cart_items_from_order(self.order)
        self.assertEqual(items[0]["custom_text_fee"], "2.50")
        self.assertEqual(items[0]["options_total"], "2.18")

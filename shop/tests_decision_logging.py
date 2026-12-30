"""Tests voor de beslispunt-logging in de shop (COMMIT_5 observability).

Borgt dat gekozen weigeringen/fallbacks een info-logregel krijgen ZONDER de
uitkomst te veranderen, en dat de happy-path stil blijft (geen log-ruis).
Drie representatieve punten: reorder-skip (service), geen afhaalpunt
(order_landing-view), retry-geweigerd (payment_retry-view).
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.test import override_settings
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine, PickupLocation
from products.models import Product, ProductPrice
from shop.services.reorder import build_cart_items_from_order

SHOP_DOMAIN = "beslislog.nl"


class ReorderSkipLoggingTests(MadeFlowTestCase):
    """build_cart_items_from_order logt waarom regels wegvallen."""

    def _make_order(self) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            total_tax=Decimal("0.90"),
        )

    def _make_line(self, order: Order, product: Product) -> OrderLine:
        return OrderLine.objects.create(
            order=order,
            product=product,
            quantity=1,
            unit_price=Decimal("2.50"),
            total_price=Decimal("2.50"),
            total_tax=Decimal("0.23"),
            tax_rate=Decimal("0.0900"),
            selected_options=[],
        )

    def test_inactive_product_is_logged(self) -> None:
        product = Product.objects.create(
            tenant=self.tenant, name="Boterkoek", vat_category=self.vat_laag, is_active=False
        )
        order = self._make_order()
        self._make_line(order, product)

        with self.assertLogs("shop.services.reorder", level="INFO") as cm:
            items, skipped = build_cart_items_from_order(order)

        # Uitkomst ongewijzigd: regel weg, skipped_count opgehoogd.
        self.assertEqual(items, [])
        self.assertEqual(skipped, 1)
        self.assertIn("reorder_lines_skipped", cm.output[0])

    def test_happy_path_logs_nothing(self) -> None:
        product = Product.objects.create(
            tenant=self.tenant, name="Croissant", vat_category=self.vat_laag, is_active=True
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("2.50")
        )
        order = self._make_order()
        self._make_line(order, product)

        with self.assertNoLogs("shop.services.reorder", level="INFO"):
            items, skipped = build_cart_items_from_order(order)
        self.assertEqual(len(items), 1)
        self.assertEqual(skipped, 0)


@override_settings(ALLOWED_HOSTS=["*"])
class OrderLandingLoggingTests(MadeFlowTestCase):
    """De landing-pagina logt als er geen afhaalpunt is."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = SHOP_DOMAIN
        self.tenant.save(update_fields=["domain"])

    def test_no_pickup_locations_is_logged(self) -> None:
        PickupLocation.objects.filter(tenant=self.tenant).delete()
        with self.assertLogs("shop.views.order_landing", level="INFO") as cm:
            resp = self.client.get("/bestellen/start/", HTTP_HOST=SHOP_DOMAIN)
        # Uitkomst ongewijzigd: pagina rendert nog steeds (200).
        self.assertEqual(resp.status_code, 200)
        self.assertIn("order_landing_no_pickup_locations", cm.output[0])

    def test_with_location_logs_nothing(self) -> None:
        PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", is_active=True, open_days=[1, 2, 3, 4, 5]
        )
        with self.assertNoLogs("shop.views.order_landing", level="INFO"):
            resp = self.client.get("/bestellen/start/", HTTP_HOST=SHOP_DOMAIN)
        self.assertEqual(resp.status_code, 200)


@override_settings(ALLOWED_HOSTS=["*"])
class PaymentRetryLoggingTests(MadeFlowTestCase):
    """payment_retry logt waarom een retry geweigerd wordt."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = SHOP_DOMAIN
        self.tenant.save(update_fields=["domain"])

    def _order_with_token(self, status: str) -> str:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=status,
            order_date=timezone.now(),
            total=Decimal("10.00"),
            pickup_date=timezone.localdate() + timedelta(days=3),
        )
        plain = order.set_tracking_token()
        order.save(update_fields=["tracking_token", "tracking_token_hash"])
        return plain

    def test_retry_refused_for_non_pending_status_is_logged(self) -> None:
        plain = self._order_with_token("processing")
        with self.assertLogs("shop.views.status", level="INFO") as cm:
            resp = self.client.post(f"/betaling/opnieuw/{plain}/", HTTP_HOST=SHOP_DOMAIN)
        # Uitkomst ongewijzigd: redirect naar bevestiging, geen nieuwe betaling.
        self.assertEqual(resp.status_code, 302)
        self.assertIn("payment_retry_refused", cm.output[0])

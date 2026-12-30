"""Tests voor de order_confirmation renderer (C7a).

De creatie-bevestiging (klant, niet-on-account) loopt nu via de email-queue.
De enqueue-helper zelf woont in orders/ en wordt getest in
orders/tests_services_order_confirmation_email.py (service-test-coverage-gate).
De directe `send_order_confirmation` blijft voor resend/fallback en is hier
niet onder test.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.utils import timezone

from branding.models import BrandKit
from core.test_base import MadeFlowTestCase
from notifications.email_queue._renderers import (
    render_order_confirmation,
    render_order_confirmation_on_account,
)
from notifications.email_queue.tasks import MAIL_TYPE_REGISTRY
from notifications.exceptions import MailgunPermanent
from orders.models import Order, OrderLine, PickupLocation
from products.models import Product, ProductPrice


class OrderConfirmationRendererTests(MadeFlowTestCase):
    """Renderer voor de orderbevestiging (klant)."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.notification_email = "info@example.com"
        self.tenant.save()
        BrandKit.load(self.tenant)
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["email"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Shop", address="X 1"
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR1",
            is_active=True,
            vat_category=self.vat_laag,
            daily_capacity=100,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.50")
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.50"),
            pickup_date=timezone.localdate() + timedelta(days=5),
            pickup_location=self.location,
        )
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=3,
            unit_price=Decimal("3.50"),
            total_price=Decimal("10.50"),
            total_tax=Decimal("0.95"),
            tax_rate=Decimal("0.0900"),
        )

    def test_render_pickup_returns_subject_html_plain_from(self) -> None:
        subject, html, plain, from_email = render_order_confirmation(
            self.tenant.id, {"order_id": self.order.id}
        )
        self.assertIn("gelukt", subject.lower())
        self.assertGreater(len(html), 0)
        self.assertGreater(len(plain), 0)
        self.assertTrue(from_email)

    @patch("notifications.context.order_lifecycle.build_order_confirmation_context")
    @patch("django.template.loader.render_to_string", return_value="<html>ok</html>")
    def test_pickup_chooses_pickup_template(
        self, mock_render: MagicMock, mock_ctx: MagicMock
    ) -> None:
        mock_ctx.return_value = {"subject": "x"}
        render_order_confirmation(self.tenant.id, {"order_id": self.order.id})
        self.assertEqual(mock_render.call_args.args[0], "emails/order_confirmed_pickup.html")

    @patch("notifications.context.order_lifecycle.build_order_confirmation_context")
    @patch("django.template.loader.render_to_string", return_value="<html>ok</html>")
    def test_delivery_chooses_delivery_template(
        self, mock_render: MagicMock, mock_ctx: MagicMock
    ) -> None:
        mock_ctx.return_value = {"subject": "x"}
        self.order.fulfilment_type = "delivery"
        self.order.save(update_fields=["fulfilment_type"])
        render_order_confirmation(self.tenant.id, {"order_id": self.order.id})
        self.assertEqual(mock_render.call_args.args[0], "emails/order_confirmed_delivery.html")

    def test_render_raises_permanent_when_order_id_missing(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_order_confirmation(self.tenant.id, {})

    def test_render_raises_permanent_when_tenant_mismatch(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_order_confirmation(self.tenant.id + 999, {"order_id": self.order.id})

    def test_render_raises_permanent_when_order_not_found(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_order_confirmation(self.tenant.id, {"order_id": 999999})

    def test_renderer_registered_in_default_registry(self) -> None:
        self.assertIn("order_confirmation", MAIL_TYPE_REGISTRY)


class OrderConfirmationOnAccountRendererTests(MadeFlowTestCase):
    """Renderer voor de zakelijke (on-account) orderbevestiging."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.notification_email = "info@example.com"
        self.tenant.save()
        BrandKit.load(self.tenant)
        self.customer.email = "zakelijk@example.com"
        self.customer.save(update_fields=["email"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Shop", address="X 1"
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR2",
            is_active=True,
            vat_category=self.vat_laag,
            daily_capacity=100,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.50")
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("10.50"),
            pickup_date=timezone.localdate() + timedelta(days=2),
            pickup_location=self.location,
            payment_term_days=30,
        )
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=3,
            unit_price=Decimal("3.50"),
            total_price=Decimal("10.50"),
            total_tax=Decimal("0.95"),
            tax_rate=Decimal("0.0900"),
        )

    def test_render_returns_subject_html_plain_from(self) -> None:
        subject, html, plain, from_email = render_order_confirmation_on_account(
            self.tenant.id, {"order_id": self.order.id}
        )
        self.assertIn("gelukt", subject.lower())
        self.assertGreater(len(html), 0)
        self.assertGreater(len(plain), 0)
        self.assertTrue(from_email)

    def test_render_raises_permanent_when_order_id_missing(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_order_confirmation_on_account(self.tenant.id, {})

    def test_render_raises_permanent_when_tenant_mismatch(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_order_confirmation_on_account(self.tenant.id + 999, {"order_id": self.order.id})

    def test_render_raises_permanent_when_order_not_found(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_order_confirmation_on_account(self.tenant.id, {"order_id": 999999})

    def test_renderer_registered_in_default_registry(self) -> None:
        self.assertIn("order_confirmation_on_account", MAIL_TYPE_REGISTRY)

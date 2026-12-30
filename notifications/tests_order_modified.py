"""Tests voor de order_modified renderer + edit-API mail-toggle (COMMIT_18)."""

from __future__ import annotations

from datetime import time, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import CustomerAccount
from branding.models import BrandKit
from core.test_base import MadeFlowTestCase
from notifications.email_queue._renderers import render_order_modified
from notifications.email_queue.tasks import MAIL_TYPE_REGISTRY
from notifications.exceptions import MailgunPermanent
from orders.models import Order, OrderLine, PickupLocation
from products.models import Product, ProductPrice


class OrderModifiedRendererTests(MadeFlowTestCase):
    """Renderer voor de wijziging-bevestigingsmail."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.notification_email = "info@example.com"
        self.tenant.save()
        BrandKit.load(self.tenant)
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
            status="pending",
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

    def test_render_order_modified_returns_subject_html_plain_from(self) -> None:
        subject, html, plain, from_email = render_order_modified(
            self.tenant.id, {"order_id": self.order.id}
        )
        self.assertIn("wijziging", subject.lower())
        self.assertIn("verwerkt", html.lower())
        self.assertGreater(len(plain), 0)
        self.assertTrue(from_email)

    def test_render_raises_permanent_when_order_id_missing(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_order_modified(self.tenant.id, {})

    def test_render_raises_permanent_when_tenant_mismatch(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_order_modified(self.tenant.id + 999, {"order_id": self.order.id})

    def test_render_raises_permanent_when_order_not_found(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_order_modified(self.tenant.id, {"order_id": 999999})

    def test_renderer_registered_in_default_registry(self) -> None:
        self.assertIn("order_modified", MAIL_TYPE_REGISTRY)


class OrderModifiedEnqueueTests(MadeFlowTestCase):
    """ViewSet enqueue: toggle aan -> mail, toggle uit -> geen mail."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Shop", address="X 1"
        )
        CustomerAccount.objects.create(
            user=self.user, customer=self.customer, tenant=self.tenant, allows_on_account=True
        )
        self.tenant.cutoff_time = time(18, 0)
        self.tenant.order_cutoff_days = 1
        self.tenant.save()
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
            status="pending",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("17.50"),
            pickup_date=timezone.localdate() + timedelta(days=5),
            pickup_location=self.location,
        )
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=5,
            unit_price=Decimal("3.50"),
            total_price=Decimal("17.50"),
            total_tax=Decimal("1.58"),
            tax_rate=Decimal("0.0900"),
        )
        self.api_client = APIClient()
        self.api_client.force_authenticate(user=self.user)

    @patch("orders.api.order_edit_views._enqueue_modified_mail")
    def test_lines_save_with_toggle_on_enqueues_mail(self, mock_enqueue) -> None:  # type: ignore[no-untyped-def]
        url = reverse("api:order-edit-update-lines", args=[self.order.id])
        response = self.api_client.post(
            url,
            {
                "lines": [{"product_id": self.product.id, "quantity": 7}],
                "send_confirmation_mail": True,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        mock_enqueue.assert_called_once()
        _, kwargs = mock_enqueue.call_args
        self.assertEqual(kwargs.get("action"), "lines")

    @patch("orders.api.order_edit_views._enqueue_modified_mail")
    def test_lines_save_with_toggle_off_no_mail(self, mock_enqueue) -> None:  # type: ignore[no-untyped-def]
        url = reverse("api:order-edit-update-lines", args=[self.order.id])
        response = self.api_client.post(
            url,
            {
                "lines": [{"product_id": self.product.id, "quantity": 7}],
                "send_confirmation_mail": False,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        mock_enqueue.assert_not_called()

    @patch("orders.api.order_edit_views._enqueue_modified_mail")
    def test_location_save_with_toggle_on_enqueues_mail(self, mock_enqueue) -> None:  # type: ignore[no-untyped-def]
        loc_b = PickupLocation.objects.create(
            tenant=self.tenant, name="2", address="2", open_days=[]
        )
        url = reverse("api:order-edit-update-location", args=[self.order.id])
        response = self.api_client.post(
            url,
            {"pickup_location_id": loc_b.id, "send_confirmation_mail": True},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        mock_enqueue.assert_called_once()
        _, kwargs = mock_enqueue.call_args
        self.assertEqual(kwargs.get("action"), "location")

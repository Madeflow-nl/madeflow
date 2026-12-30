"""Tests voor de status-mail renderers via de email-queue (C7b).

De status-mails (betaling mislukt, verzonden, geannuleerd, bakker-melding) lopen
nu via de queue. De enqueue-helpers wonen in orders/ en worden getest in
orders/tests_services_order_status_email.py (service-test-coverage-gate).
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from accounts.models import CustomerAccount
from branding.models import BrandKit
from core.test_base import MadeFlowTestCase
from notifications.email_queue._renderers import (
    render_consumer_welcome,
    render_new_order_bakery,
    render_order_cancelled,
    render_order_shipped,
    render_payment_failed,
    render_receipt,
)
from notifications.email_queue.tasks import MAIL_TYPE_REGISTRY
from notifications.exceptions import MailgunPermanent
from orders.models import Order, OrderLine, PickupLocation
from products.models import Product, ProductPrice


class StatusRendererTestBase(MadeFlowTestCase):
    """Gedeelde order-setUp voor de status-renderer-tests."""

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
            sku="BRS1",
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
            pickup_date=timezone.localdate() + timedelta(days=2),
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


class PaymentFailedRendererTests(StatusRendererTestBase):
    """Renderer voor de 'betaling mislukt'-mail."""

    def test_render_returns_subject_html_plain_from(self) -> None:
        subject, html, plain, from_email = render_payment_failed(
            self.tenant.id, {"order_id": self.order.id}
        )
        self.assertIn("betaling", subject.lower())
        self.assertGreater(len(html), 0)
        self.assertGreater(len(plain), 0)
        self.assertTrue(from_email)

    def test_render_raises_permanent_when_order_id_missing(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_payment_failed(self.tenant.id, {})

    def test_render_raises_permanent_when_tenant_mismatch(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_payment_failed(self.tenant.id + 999, {"order_id": self.order.id})

    def test_render_raises_permanent_when_order_not_found(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_payment_failed(self.tenant.id, {"order_id": 999999})

    def test_renderer_registered_in_default_registry(self) -> None:
        self.assertIn("payment_failed", MAIL_TYPE_REGISTRY)


class PaymentFailedRetryLinkTests(StatusRendererTestBase):
    """De "Opnieuw betalen"-knop in de mail moet ergens op uitkomen.

    Twee regressies zaten hier tegelijk: de link was een relatief pad (in een
    mailclient gaat dat nergens heen) naar een POST-only endpoint (een mailklik
    is een GET, dus een kale 405). Beide keren klikte de klant die alsnog wilde
    betalen op niets.
    """

    def test_link_is_absoluut_op_de_shop_host(self) -> None:
        self.tenant.domain = "bestellen.testbakker.nl"
        self.tenant.save(update_fields=["domain"])

        _, html, _, _ = render_payment_failed(self.tenant.id, {"order_id": self.order.id})

        self.assertIn(
            f'href="https://bestellen.testbakker.nl/betaling/mislukt/{self.order.tracking_token}/"',
            html,
        )

    def test_link_wijst_niet_naar_het_post_only_endpoint(self) -> None:
        _, html, _, _ = render_payment_failed(self.tenant.id, {"order_id": self.order.id})

        self.assertNotIn("/betaling/opnieuw/", html)


class OrderShippedRendererTests(StatusRendererTestBase):
    """Renderer voor de 'bestelling onderweg'-mail."""

    def test_render_returns_subject_html_plain_from(self) -> None:
        subject, html, plain, from_email = render_order_shipped(
            self.tenant.id, {"order_id": self.order.id}
        )
        self.assertIn("onderweg", subject.lower())
        self.assertGreater(len(html), 0)
        self.assertGreater(len(plain), 0)
        self.assertTrue(from_email)

    def test_render_raises_permanent_when_order_id_missing(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_order_shipped(self.tenant.id, {})

    def test_render_raises_permanent_when_tenant_mismatch(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_order_shipped(self.tenant.id + 999, {"order_id": self.order.id})

    def test_render_raises_permanent_when_order_not_found(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_order_shipped(self.tenant.id, {"order_id": 999999})

    def test_renderer_registered_in_default_registry(self) -> None:
        self.assertIn("order_shipped", MAIL_TYPE_REGISTRY)


class OrderCancelledRendererTests(StatusRendererTestBase):
    """Renderer voor de 'bestelling geannuleerd'-mail."""

    def test_render_returns_subject_html_plain_from(self) -> None:
        subject, html, plain, from_email = render_order_cancelled(
            self.tenant.id, {"order_id": self.order.id}
        )
        self.assertIn("geannuleerd", subject.lower())
        self.assertGreater(len(html), 0)
        self.assertGreater(len(plain), 0)
        self.assertTrue(from_email)

    def test_render_raises_permanent_when_order_id_missing(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_order_cancelled(self.tenant.id, {})

    def test_render_raises_permanent_when_tenant_mismatch(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_order_cancelled(self.tenant.id + 999, {"order_id": self.order.id})

    def test_render_raises_permanent_when_order_not_found(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_order_cancelled(self.tenant.id, {"order_id": 999999})

    def test_renderer_registered_in_default_registry(self) -> None:
        self.assertIn("order_cancelled", MAIL_TYPE_REGISTRY)


class NewOrderBakeryRendererTests(StatusRendererTestBase):
    """Renderer voor de 'nieuwe bestelling'-melding aan de bakker."""

    def test_render_returns_subject_html_plain_from(self) -> None:
        subject, html, plain, from_email = render_new_order_bakery(
            self.tenant.id, {"order_id": self.order.id}
        )
        self.assertIn("bestelling", subject.lower())
        self.assertGreater(len(html), 0)
        self.assertGreater(len(plain), 0)
        self.assertTrue(from_email)

    def test_render_raises_permanent_when_order_id_missing(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_new_order_bakery(self.tenant.id, {})

    def test_render_raises_permanent_when_tenant_mismatch(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_new_order_bakery(self.tenant.id + 999, {"order_id": self.order.id})

    def test_render_raises_permanent_when_order_not_found(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_new_order_bakery(self.tenant.id, {"order_id": 999999})

    def test_renderer_registered_in_default_registry(self) -> None:
        self.assertIn("bakery_new_order", MAIL_TYPE_REGISTRY)


class ReceiptRendererTests(StatusRendererTestBase):
    """Renderer voor de kassa-bon (inline-HTML)."""

    def test_render_returns_subject_html_plain_from(self) -> None:
        subject, html, plain, from_email = render_receipt(
            self.tenant.id, {"order_id": self.order.id}
        )
        self.assertIn("bon", subject.lower())
        self.assertGreater(len(html), 0)
        self.assertGreater(len(plain), 0)
        self.assertTrue(from_email)

    def test_render_raises_permanent_when_order_id_missing(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_receipt(self.tenant.id, {})

    def test_render_raises_permanent_when_tenant_mismatch(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_receipt(self.tenant.id + 999, {"order_id": self.order.id})

    def test_render_raises_permanent_when_order_not_found(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_receipt(self.tenant.id, {"order_id": 999999})

    def test_renderer_registered_in_default_registry(self) -> None:
        self.assertIn("kassa_receipt", MAIL_TYPE_REGISTRY)


class ConsumerWelcomeRendererTests(MadeFlowTestCase):
    """Renderer voor de klant-welkom-mail (account-gebaseerd, geen order)."""

    def setUp(self) -> None:
        super().setUp()
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["email"])
        self.account = CustomerAccount.objects.create(
            user=self.user, customer=self.customer, tenant=self.tenant
        )

    def test_render_returns_subject_html_plain_from(self) -> None:
        subject, html, plain, from_email = render_consumer_welcome(
            self.tenant.id, {"account_id": self.account.id}
        )
        self.assertGreater(len(subject), 0)
        self.assertGreater(len(html), 0)
        self.assertGreater(len(plain), 0)
        self.assertTrue(from_email)

    def test_render_raises_permanent_when_account_id_missing(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_consumer_welcome(self.tenant.id, {})

    def test_render_raises_permanent_when_tenant_mismatch(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_consumer_welcome(self.tenant.id + 999, {"account_id": self.account.id})

    def test_render_raises_permanent_when_account_not_found(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_consumer_welcome(self.tenant.id, {"account_id": 999999})

    def test_renderer_registered_in_default_registry(self) -> None:
        self.assertIn("consumer_welcome", MAIL_TYPE_REGISTRY)

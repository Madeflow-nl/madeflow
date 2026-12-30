"""Tests voor de betaalverzoek-mail (COMMIT_3): renderer, template en enqueue.

Dekt de misbruikscenario's: geen knop zonder betaallink of bij een al-betaalde
order, en het "let op"-kader alleen bij de instelling-flag aan.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.template.loader import render_to_string
from django.utils import timezone

from branding.models import BrandKit
from core.test_base import MadeFlowTestCase
from notifications.context.order_lifecycle import build_order_confirmation_context
from notifications.email_queue._renderers import render_order_payment_request
from notifications.email_queue.tasks import MAIL_TYPE_REGISTRY
from orders.models import Order, OrderLine, PickupLocation
from orders.services._order_confirmation_email import enqueue_order_payment_request
from payments.models import Payment
from products.models import Product, ProductPrice

_LINK = "https://paymentlink.mollie.com/betaal"


class OrderPaymentRequestMailTests(MadeFlowTestCase):
    """Renderer + template voor de betaalverzoek-mail."""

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
            status="pending",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("10.50"),
            pickup_date=timezone.localdate() + timedelta(days=5),
            pickup_location=self.location,
            mollie_payment_link_id="pl_abc",
            payment_link_url=_LINK,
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

    def test_registered_in_registry(self) -> None:
        self.assertIn("order_payment_request", MAIL_TYPE_REGISTRY)

    def test_render_has_payment_button_with_amount(self) -> None:
        """Betaalverzoek-mail: onderwerp + Betaal-nu-knop met bedrag en link."""
        subject, html, plain, from_email = render_order_payment_request(
            self.tenant.id, {"order_id": self.order.id}
        )
        self.assertTrue(subject.startswith("Betaalverzoek"))
        self.assertIn(_LINK, html)
        self.assertIn("Betaal nu €", html)
        self.assertIn("10,50", html)
        # Onbetaald betaalverzoek: geen "Voldaan"-drift in de orderkaart.
        self.assertIn("Nog te voldoen", html)
        self.assertNotIn("Voldaan", html)
        self.assertTrue(from_email)

    def test_no_button_without_link(self) -> None:
        """Geen betaallink -> geen kapotte/lege knop."""
        self.order.payment_link_url = ""
        self.order.save(update_fields=["payment_link_url"])
        _, html, _, _ = render_order_payment_request(self.tenant.id, {"order_id": self.order.id})
        self.assertNotIn("Betaal nu €", html)

    def test_no_button_when_already_paid(self) -> None:
        """Al betaalde order -> geen 'Betaal nu'-knop."""
        Payment.objects.create(
            order=self.order, status="paid", amount=Decimal("10.50"), method="ideal"
        )
        _, html, _, _ = render_order_payment_request(self.tenant.id, {"order_id": self.order.id})
        self.assertNotIn("Betaal nu €", html)
        # Betaalde order: orderkaart toont "Voldaan", geen openstaand-tekst.
        self.assertIn("Voldaan via iDEAL", html)

    def test_settle_notice_only_when_flag_on(self) -> None:
        """Het 'let op, pas vast na betaling'-kader verschijnt alleen bij flag-aan."""
        context = build_order_confirmation_context(self.order)
        context["show_payment_button"] = True
        context["payment_link_url"] = _LINK
        context["payment_cta_text"] = "Betaal nu € 10,50"

        context["settle_after_payment"] = True
        html_on = render_to_string("emails/order_confirmed_pickup.html", context)
        self.assertIn("pas definitief vast", html_on)

        context["settle_after_payment"] = False
        html_off = render_to_string("emails/order_confirmed_pickup.html", context)
        self.assertNotIn("pas definitief vast", html_off)


class EnqueueOrderPaymentRequestTests(MadeFlowTestCase):
    """De enqueue-helper die COMMIT_4 aanroept."""

    def setUp(self) -> None:
        super().setUp()
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["email"])
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("10.50"),
            payment_link_url=_LINK,
        )

    @patch("orders.services._order_confirmation_email.enqueue")
    def test_enqueue_uses_own_type_and_key(self, mock_enqueue: MagicMock) -> None:
        """Eigen mail_type + stabiele key, los van de bevestiging."""
        with self.captureOnCommitCallbacks(execute=True):
            enqueue_order_payment_request(self.order)
        mock_enqueue.assert_called_once()
        kwargs = mock_enqueue.call_args.kwargs
        self.assertEqual(kwargs["mail_type"], "order_payment_request")
        self.assertEqual(kwargs["idempotency_key"], f"order-payment-request:{self.order.pk}")

    @patch("orders.services._order_confirmation_email.enqueue")
    def test_no_enqueue_without_recipient(self, mock_enqueue: MagicMock) -> None:
        """Klant zonder e-mail: niets enqueuen."""
        self.customer.email = ""
        self.customer.save(update_fields=["email"])
        with self.captureOnCommitCallbacks(execute=True):
            enqueue_order_payment_request(self.order)
        mock_enqueue.assert_not_called()

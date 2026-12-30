"""Tests voor ``notifications/refund.py`` (refund-fail baker-mail)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.core import mail
from django.core.mail import EmailMultiAlternatives
from django.test import TestCase, override_settings
from django.utils import timezone

from core.models import Tenant
from customers.models import Customer
from notifications.refund import send_refund_failed_to_owner
from orders.models import Order, PickupLocation
from payments.models import Payment


class SendRefundFailedToOwnerTests(TestCase):
    """Tests voor de ``send_refund_failed_to_owner`` baker-mail."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.tenant.is_demo = False
        self.tenant.notification_email = "bakker@example.nl"
        self.tenant.notification_preference = "email"
        self.tenant.save(update_fields=["is_demo", "notification_email", "notification_preference"])
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Mail Klant", email="mk@test.nl"
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel Mail", type="shop", is_active=True
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="cancelled",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("18.50"),
            pickup_date=date(2026, 3, 15),
            pickup_location=self.location,
        )
        Payment.objects.create(
            order=self.order,
            amount=Decimal("18.50"),
            status="paid",
            mollie_payment_id="tr_mail_test",
            paid_at=timezone.now(),
        )

    def test_send_happy_path(self) -> None:
        """Mail wordt verzonden naar notification_email met de juiste velden."""
        ok = send_refund_failed_to_owner(self.order, "Mollie gateway timeout")

        self.assertTrue(ok)
        self.assertEqual(len(mail.outbox), 1)
        msg = mail.outbox[0]
        self.assertIn("bakker@example.nl", msg.to)
        # Subject bevat order-nummer.
        self.assertIn(str(self.order.order_number), msg.subject)
        # Body bevat de foutmelding en bedrag.
        assert isinstance(msg, EmailMultiAlternatives)
        body_html = str(msg.alternatives[0][0]) if msg.alternatives else msg.body
        self.assertIn("Mollie gateway timeout", body_html)
        self.assertIn("18.50", body_html)

    def test_skip_demo_tenant(self) -> None:
        """Demo-tenants krijgen nooit een refund-fail-mail."""
        self.tenant.is_demo = True
        self.tenant.save(update_fields=["is_demo"])

        ok = send_refund_failed_to_owner(self.order, "Whatever")

        self.assertFalse(ok)
        self.assertEqual(len(mail.outbox), 0)

    def test_skip_inbox_preference(self) -> None:
        """Tenants met preference='inbox' krijgen geen baker-mail."""
        self.tenant.notification_preference = "inbox"
        self.tenant.save(update_fields=["notification_preference"])

        ok = send_refund_failed_to_owner(self.order, "Whatever")

        self.assertFalse(ok)
        self.assertEqual(len(mail.outbox), 0)

    @override_settings(BAKERY_NOTIFICATION_EMAIL="")
    def test_skip_when_no_recipient(self) -> None:
        """Geen notification_email én geen fallback-setting: skip met log."""
        self.tenant.notification_email = ""
        self.tenant.save(update_fields=["notification_email"])

        ok = send_refund_failed_to_owner(self.order, "Whatever")

        self.assertFalse(ok)
        self.assertEqual(len(mail.outbox), 0)

    @override_settings(BAKERY_NOTIFICATION_EMAIL="fallback@bakerybackoffice.test")
    def test_uses_fallback_email_setting(self) -> None:
        """Lege tenant.notification_email valt terug op settings.BAKERY_NOTIFICATION_EMAIL."""
        self.tenant.notification_email = ""
        self.tenant.save(update_fields=["notification_email"])

        ok = send_refund_failed_to_owner(self.order, "Probleem")

        self.assertTrue(ok)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("fallback@bakerybackoffice.test", mail.outbox[0].to)

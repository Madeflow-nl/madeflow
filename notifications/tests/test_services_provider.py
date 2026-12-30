"""Tests voor de per-tenant provider-resolver + portabele verzend-metadata (C5).

Dekt:
- active_provider: per-tenant override wint van de globale default.
- connection_for: respecteert console/locmem (dev/test), kiest de juiste
  provider-backend wanneer er echt een provider geconfigureerd is, en is
  fail-closed bij een onbekende provider.
- send_email + send_email_task zetten provider-agnostische metadata/tags.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock

from anymail.backends.mailgun import EmailBackend as MailgunBackend
from anymail.backends.postmark import EmailBackend as PostmarkBackend
from django.core import mail
from django.core.exceptions import ImproperlyConfigured
from django.core.mail import EmailMultiAlternatives
from django.test import TestCase, override_settings
from django.utils import timezone

from core.models import Tenant
from customers.models import Customer
from notifications.context import build_order_confirmation_context
from notifications.mail_routing import apply_routing
from notifications.services import send_email
from notifications.services.provider import active_provider, connection_for
from orders.models import Order, OrderLine, PickupLocation
from products.models import Product

# Beide tokens aanwezig zodat get_connection voor elke backend kan initialiseren.
_BOTH_PROVIDERS = {
    "MAILGUN_API_KEY": "mg-key",
    "MAILGUN_SENDER_DOMAIN": "mg.example.nl",
    "POSTMARK_SERVER_TOKEN": "pm-token",
}


class ActiveProviderTests(TestCase):
    @override_settings(EMAIL_PROVIDER="mailgun")
    def test_lege_override_volgt_globale_default(self) -> None:
        tenant = Tenant.load()
        tenant.email_provider = ""
        self.assertEqual(active_provider(tenant), "mailgun")

    @override_settings(EMAIL_PROVIDER="mailgun")
    def test_override_wint_van_default(self) -> None:
        tenant = Tenant.load()
        tenant.email_provider = "postmark"
        self.assertEqual(active_provider(tenant), "postmark")

    @override_settings(EMAIL_PROVIDER="postmark")
    def test_tenant_none_volgt_globale_default(self) -> None:
        self.assertEqual(active_provider(None), "postmark")


class ConnectionForTests(TestCase):
    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_console_locmem_backend_geeft_geen_connection(self) -> None:
        # Dev/test: laat de default-backend met rust (geen provider forceren).
        tenant = Tenant.load()
        tenant.email_provider = "postmark"
        self.assertIsNone(connection_for(tenant))

    @override_settings(
        EMAIL_BACKEND="anymail.backends.mailgun.EmailBackend",
        EMAIL_PROVIDER="mailgun",
        ANYMAIL=_BOTH_PROVIDERS,
    )
    def test_override_postmark_kiest_postmark_connection(self) -> None:
        # Globale default mailgun, tenant los op postmark -> override wint.
        tenant = Tenant.load()
        tenant.email_provider = "postmark"
        conn = connection_for(tenant)
        self.assertIsInstance(conn, PostmarkBackend)

    @override_settings(
        EMAIL_BACKEND="anymail.backends.mailgun.EmailBackend",
        EMAIL_PROVIDER="mailgun",
        ANYMAIL=_BOTH_PROVIDERS,
    )
    def test_default_mailgun_kiest_mailgun_connection(self) -> None:
        tenant = Tenant.load()
        tenant.email_provider = ""
        conn = connection_for(tenant)
        self.assertIsInstance(conn, MailgunBackend)

    @override_settings(EMAIL_BACKEND="anymail.backends.mailgun.EmailBackend")
    def test_onbekende_provider_is_fail_closed(self) -> None:
        # Onbekende provider -> stoppen, niet stil naar een andere provider.
        tenant = Tenant.load()
        tenant.email_provider = "sendgrid"
        with self.assertRaises(ImproperlyConfigured):
            connection_for(tenant)


class ApplyRoutingTests(TestCase):
    @staticmethod
    def _msg() -> EmailMultiAlternatives:
        # Vers bericht: esp_extra is nog niet gezet (Anymail-attribuut).
        return EmailMultiAlternatives(subject="s", body="b", to=["x@y.nl"])

    def test_mailgun_provider_zet_esp_extra(self) -> None:
        tenant = MagicMock(email_provider="mailgun", mailgun_domain="mg.bakker.nl")
        msg = self._msg()
        apply_routing(msg, tenant)
        self.assertEqual(getattr(msg, "esp_extra", None), {"sender_domain": "mg.bakker.nl"})

    def test_postmark_provider_zet_geen_esp_extra(self) -> None:
        # Postmark routeert via het From-domein; geen esp_extra.
        tenant = MagicMock(email_provider="postmark", mailgun_domain="mg.bakker.nl")
        msg = self._msg()
        apply_routing(msg, tenant)
        self.assertFalse(hasattr(msg, "esp_extra"))

    def test_tenant_none_is_noop(self) -> None:
        msg = self._msg()
        apply_routing(msg, None)
        self.assertFalse(hasattr(msg, "esp_extra"))


class SendEmailMetadataTests(TestCase):
    """De directe send_email-laag zet portabele metadata/tags op het bericht."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.tenant.name = "Test Bakkerij"
        self.tenant.slug = "test-bakkerij"
        self.tenant.save()
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Jan", email="jan@example.com"
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Croissant", sku="CRO-1", is_active=True
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-15",
            status="processing",
            order_date=timezone.now(),
            total=Decimal("7.50"),
            fulfilment_type="pickup",
        )
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=3,
            unit_price=Decimal("2.50"),
            total_price=Decimal("7.50"),
        )

    def test_send_email_zet_metadata_en_tags(self) -> None:
        send_email(
            template_name="emails/order_confirmed_pickup.html",
            context=build_order_confirmation_context(self.order),
            recipient_email="test@example.com",
            tenant=self.tenant,
            email_type="order_confirmation",
            order_id=self.order.pk,
        )
        self.assertEqual(len(mail.outbox), 1)
        # metadata/tags zijn Anymail-attributen (niet in de Django-typestubs).
        metadata = mail.outbox[0].__dict__["metadata"]
        tags = mail.outbox[0].__dict__["tags"]
        self.assertEqual(metadata["tenant_id"], str(self.tenant.pk))
        self.assertEqual(metadata["email_type"], "order_confirmation")
        self.assertEqual(metadata["order_id"], str(self.order.pk))
        self.assertEqual(metadata["invoice_id"], "")
        self.assertEqual(tags, ["order_confirmation"])

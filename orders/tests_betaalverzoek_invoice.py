"""COMMIT_6: factuur-na-betaling bij een betaalverzoek (opt-in via wants_invoice).

Verify-and-test: de keten bestaat al (``_auto_create_invoice`` als side-effect van
de ``pending -> processing``-transitie, getriggerd door COMMIT_2's webhook). Deze
tests bewijzen dat het end-to-end werkt en dat on-account niet dubbel loopt.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from branding.models import BrandKit
from core.models import Tenant
from customers.models import Customer
from orders.models import Order, OrderLine
from orders.services.order_payment_confirm import confirm_order_paid_from_mollie
from products.models import Product, VatCategory

_PAID_LINK = {"paidAt": "2026-07-10T10:30:00+00:00"}


class BetaalverzoekInvoiceTestBase(TestCase):
    def setUp(self) -> None:
        cache.clear()
        self.tenant = Tenant.load()
        self.tenant.kvk_number = "12345678"
        self.tenant.btw_number = "NL001234567B01"
        self.tenant.iban = "NL00 INGB 0001 2345 67"
        self.tenant.invoice_prefix = "F"
        self.tenant.mollie_api_key = "test_key_123"
        self.tenant.save()
        BrandKit.load(self.tenant)

        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Test Klant", email="test@example.com"
        )
        self.vat_laag = VatCategory.objects.get(slug="laag", tenant=self.tenant)
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR001",
            is_active=True,
            vat_category=self.vat_laag,
        )

        # Mail-queue isoleren (anders raakt _send_processing_emails de Redis-broker).
        for target in (
            "orders.services._order_confirmation_email.enqueue_order_confirmation",
            "orders.services._order_confirmation_email.enqueue_order_confirmation_on_account",
            "orders.services._order_status_email.enqueue_new_order_notification",
        ):
            p = patch(target, return_value=True)
            p.start()
            self.addCleanup(p.stop)

        # Factuurmail stubben: we checken dat 'ie wordt aangeroepen, niet de PDF.
        self.send_invoice = patch(
            "orders.services.invoice_email.send_invoice_email", return_value=True
        ).start()
        self.addCleanup(patch.stopall)

    def _betaalverzoek_order(self, *, wants_invoice: bool) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            wants_invoice=wants_invoice,
            mollie_payment_link_id="pl_abc",
            billing_name="Test Klant",
            billing_email="test@example.com",
            billing_address_1="Teststraat 1",
            billing_postcode="1234 AB",
            billing_city="Teststad",
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            tax_rate=Decimal("0.0900"),
        )
        return order


class BetaalverzoekInvoiceTests(BetaalverzoekInvoiceTestBase):
    @patch("mollie.api.client.Client")
    def test_optin_creates_paid_invoice_and_mails(self, mock_cls: MagicMock) -> None:
        """wants_invoice=True: na de webhook een factuur, betaald + gemaild."""
        mock_client = MagicMock()
        mock_cls.return_value = mock_client
        mock_client.payment_links.get.return_value = _PAID_LINK

        order = self._betaalverzoek_order(wants_invoice=True)
        result = confirm_order_paid_from_mollie(order)

        self.assertEqual(result, "paid")
        order.refresh_from_db()
        self.assertEqual(order.status, "processing")
        self.assertIsNotNone(order.invoice)
        assert order.invoice is not None
        self.assertTrue(order.invoice.is_paid)
        self.send_invoice.assert_called_once()

    @patch("mollie.api.client.Client")
    def test_optout_creates_no_invoice(self, mock_cls: MagicMock) -> None:
        """wants_invoice=False: geen factuur, geen factuurmail."""
        mock_client = MagicMock()
        mock_cls.return_value = mock_client
        mock_client.payment_links.get.return_value = _PAID_LINK

        order = self._betaalverzoek_order(wants_invoice=False)
        confirm_order_paid_from_mollie(order)

        order.refresh_from_db()
        self.assertEqual(order.status, "processing")
        self.assertIsNone(order.invoice)
        self.send_invoice.assert_not_called()

    def test_on_account_optin_skips_auto_invoice(self) -> None:
        """On-account order (loopt via de verzamel-run): geen auto-factuur, geen dubbele."""
        from orders.services.order_status import OrderStatusService

        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            wants_invoice=True,
            billing_name="Test Klant",
            billing_email="test@example.com",
            billing_address_1="Teststraat 1",
            billing_postcode="1234 AB",
            billing_city="Teststad",
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            tax_rate=Decimal("0.0900"),
        )
        OrderStatusService().transition(order, "processing", via="system")

        order.refresh_from_db()
        self.assertIsNone(order.invoice)  # verzamel-run is de bron, geen dubbele
        self.send_invoice.assert_not_called()

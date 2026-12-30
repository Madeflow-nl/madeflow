"""Hertest 2 (11 dec 2026, besluit productowner): factureren trekt de open orderlink in.

Scenario: betaalverzoek gestuurd, daarna gefactureerd. De oude link is gearchiveerd en betalen
kan alleen nog via de factuur. Lukt intrekken niet, dan komt er geen factuur. Mollie gemockt.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import Client
from django.urls import reverse

from alerts.models import Alert
from branding.models import BrandKit
from core.exceptions import InvoiceValidationError
from core.models import ActivityLog
from core.test_base import FrozenTimeMixin
from orders.models import Invoice, Order, OrderLine
from orders.services import order_payment_link_opnieuw as opnieuw
from orders.services.invoice_service import create_invoice_for_order
from orders.tests_services_betaalverzoek_opnieuw import _Basis, _mollie
from payments.models import Payment
from products.models import Product


def _betaalde_link() -> dict[str, object]:
    return {"paidAt": "2026-05-06T10:00:00+00:00", "amount": {"currency": "EUR", "value": "110.00"}}


class FactuurTrektLinkInTests(FrozenTimeMixin, _Basis):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.kvk_number = "12345678"
        self.tenant.btw_number = "NL001234567B01"
        self.tenant.iban = "NL00 INGB 0001 2345 67"
        self.tenant.invoice_prefix = "F"
        self.tenant.save()
        BrandKit.load(self.tenant)
        for doel in (
            "orders.services._order_confirmation_email.enqueue_klantmail",
            "orders.services._order_status_email.enqueue_new_order_notification",
        ):
            p = patch(doel, return_value=True)
            p.start()
            self.addCleanup(p.stop)

        self.order = self._order(
            status="processing",
            payment_method="not_paid",
            payment_link_url="",
            mollie_payment_link_id=None,
            billing_name="Test Klant",
            billing_email="test@example.com",
            billing_address_1="Teststraat 1",
            billing_postcode="1234 AB",
            billing_city="Teststad",
        )
        product = Product.objects.create(
            tenant=self.tenant,
            name="Speculaas",
            sku="SP1",
            is_active=True,
            vat_category=self.vat_laag,
        )
        OrderLine.objects.create(
            order=self.order,
            product=product,
            quantity=1,
            unit_price=Decimal("110.00"),
            total_price=Decimal("110.00"),
            total_tax=Decimal("9.08"),
            tax_rate=Decimal("0.0900"),
        )
        # Betaalverzoek gestuurd: pl_nieuw staat open.
        uitkomst, _enqueue = self._stuur(_mollie())
        self.assertEqual(uitkomst.status, opnieuw.VERSTUURD)
        self.order = Order.objects.get(pk=self.order.pk)
        self.assertEqual(self.order.mollie_payment_link_id, "pl_nieuw")

    def _factureer(self, client: MagicMock) -> Invoice:
        with patch("mollie.api.client.Client", return_value=client):
            return create_invoice_for_order(self.order, self.tenant)

    def test_factureren_archiveert_de_open_link(self) -> None:
        client = _mollie()
        factuur = self._factureer(client)

        client.perform_http_call.assert_called_once_with(
            "PATCH", "payment-links/pl_nieuw", data={"archived": True}
        )
        order = Order.objects.get(pk=self.order.pk)
        self.assertEqual(order.invoice_id, factuur.pk)
        self.assertEqual(order.payment_link_url, "")
        self.assertIsNone(order.mollie_payment_link_id)
        self.assertTrue(
            ActivityLog.objects.filter(
                action=opnieuw.ACTIE_INGETROKKEN_FACTUUR, changes__oude_link_id="pl_nieuw"
            ).exists()
        )
        # Betalen kan alleen nog via de factuur: geen nieuwe orderlink mogelijk.
        self.assertFalse(opnieuw.betaalverzoek_opnieuw_mogelijk(order))

    def test_late_betaling_op_ingetrokken_link_geeft_alert(self) -> None:
        self._factureer(_mollie())
        client = _mollie()
        client.payment_links.get.return_value = _betaalde_link()
        with (
            patch("mollie.api.client.Client", return_value=client),
            self.assertLogs("orders.services.order_payment_link_opnieuw", level="ERROR"),
        ):
            Client().post(reverse("api:payments-order-webhook"), {"id": "pl_nieuw"})
        self.assertTrue(
            Alert.objects.filter(
                alert_type="payment_without_order_activation", related_object_id=self.order.pk
            ).exists()
        )
        self.assertFalse(Payment.objects.filter(order=self.order).exists())

    def test_intrekken_mislukt_geen_factuur(self) -> None:
        client = _mollie(archiveer_status=500)
        with self.assertRaises(InvoiceValidationError) as ctx:
            self._factureer(client)
        self.assertIn("niet bij Mollie kon worden ingetrokken", str(ctx.exception))
        order = Order.objects.get(pk=self.order.pk)
        self.assertIsNone(order.invoice_id)
        self.assertEqual(order.mollie_payment_link_id, "pl_nieuw")
        self.assertFalse(Invoice.objects.exists())

    def test_link_al_betaald_wordt_vastgelegd(self) -> None:
        client = _mollie()
        client.payment_links.get.return_value = _betaalde_link()
        self._factureer(client)
        client.perform_http_call.assert_not_called()
        order = Order.objects.get(pk=self.order.pk)
        self.assertTrue(order.is_paid)
        self.assertIsNotNone(order.invoice_id)
        self.assertTrue(Payment.objects.filter(order=order, status="paid").exists())

    def test_zonder_link_ongemoeid(self) -> None:
        Order.objects.filter(pk=self.order.pk).update(
            payment_link_url="", mollie_payment_link_id=None
        )
        self.order = Order.objects.get(pk=self.order.pk)
        client = _mollie()
        self._factureer(client)
        client.payment_links.get.assert_not_called()
        client.perform_http_call.assert_not_called()

    def test_sluit_open_link_voor_factuur_direct(self) -> None:
        client = _mollie(archiveer_status=500)
        with (
            patch("mollie.api.client.Client", return_value=client),
            self.assertRaises(opnieuw.LinkNietDicht),
        ):
            opnieuw.sluit_open_link_voor_factuur(self.order)
        with patch("mollie.api.client.Client", return_value=_mollie()):
            opnieuw.sluit_open_link_voor_factuur(self.order)
        self.assertIsNone(Order.objects.get(pk=self.order.pk).mollie_payment_link_id)

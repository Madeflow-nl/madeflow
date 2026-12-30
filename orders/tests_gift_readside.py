"""Spec 37 (MVP): bakkerijdocumenten en EUR 0-factuur kloppen bij een cadeauorder.

Een EUR 0-cadeauorder heeft geen betaalwijze en geen Payment. Overal geldt dan:
niets te betalen, geen lege of "Onbekend"-betaalwijze, en een gevraagde factuur
is meteen voldaan, zonder betaallink of herinnering.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.urls import reverse

from api.serializers.webshop_order import OrderStatusSerializer
from gifts.models import GiftGrant
from notifications.context.order_lifecycle import build_new_order_bakery_context
from orders.models import Order
from orders.services.invoice_service import create_invoice_for_order
from orders.services.order_create import OrderLineInput
from orders.services.order_status import OrderStatusService
from orders.tests_services_gift_checkout import GiftCheckoutBase
from payments.models import Payment

KEY = "66666666-6666-4666-8666-666666666666"


class GiftReadsideBase(GiftCheckoutBase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.kvk_number, self.tenant.btw_number = "12345678", "NL001234567B01"
        self.tenant.iban = "NL91ABNA0417164300"
        self.tenant.save()
        self.order, _token = self._create([], payment_method="", idempotency_key=KEY)
        self.order.refresh_from_db()


class ZeroOrderPaymentTextTests(GiftReadsideBase):
    def test_zero_gift_order_reads_as_nothing_to_pay(self) -> None:
        self.assertEqual((self.order.total, self.order.payment_method), (Decimal("0.00"), ""))
        self.assertTrue(self.order.needs_no_payment)
        self.assertTrue(self.order.is_paid)
        self.assertEqual(self.order.packing_slip_payment_text, "Niets te betalen")
        self.assertEqual(self.order.payment_method_label, "Geen betaling nodig")
        self.assertEqual(OrderStatusSerializer(self.order).data["payment_status"], "paid")
        context = build_new_order_bakery_context(self.order)
        self.assertEqual(context["payment_method_display"], "Geen betaling nodig")

    def test_paid_extra_keeps_normal_payment_texts(self) -> None:
        self.grant = self._fresh_grant()
        order, _ = self._create(
            [OrderLineInput(product_id=self.extra.pk, quantity=1)],
            payment_method="cod",
            idempotency_key="77777777-7777-4777-8777-777777777777",
        )
        self.assertFalse(order.needs_no_payment)
        self.assertEqual(order.packing_slip_payment_text, "Te voldoen bij afhalen")
        self.assertEqual(order.payment_method_label, order.get_payment_method_display())
        self.assertEqual(OrderStatusSerializer(order).data["payment_status"], "cod")

    def test_empty_method_with_amount_is_not_free(self) -> None:
        Order.objects.filter(pk=self.order.pk).update(total=Decimal("2.50"))
        self.order.refresh_from_db()
        self.assertFalse(self.order.needs_no_payment)
        self.assertFalse(self.order.is_paid)
        self.assertEqual(self.order.packing_slip_payment_text, "Onbekend")

    def test_backoffice_detail_and_quickview_show_clear_payment(self) -> None:
        for url in (
            reverse("orders:detail", args=[self.order.pk]),
            reverse("orders:order_quickview", args=[self.order.pk]),
        ):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                body = response.content.decode()
                self.assertIn("Geen betaling nodig", body)
                self.assertNotIn("Onbekend", body)

    def _fresh_grant(self) -> GiftGrant:
        from gifts.services.issuance import issue_signup_gift

        grant, _ = issue_signup_gift(self.tenant, self.grant.campaign_id, "anne@example.com")
        return grant


class ZeroInvoiceTests(GiftReadsideBase):
    def test_requested_invoice_is_settled_without_payment(self) -> None:
        invoice = create_invoice_for_order(self.order, self.tenant)
        self.assertTrue(invoice.is_paid)
        self.assertIsNotNone(invoice.paid_at)
        self.assertEqual(invoice.total_incl_vat, Decimal("0.00"))
        self.assertFalse(Payment.objects.filter(order=self.order).exists())

    @patch("orders.services.invoice_email.send_invoice_email", return_value=True)
    def test_auto_invoice_on_zero_gift_order_is_paid_and_mailed_once(
        self, send_invoice: MagicMock
    ) -> None:
        Order.objects.filter(pk=self.order.pk).update(
            wants_invoice=True, billing_email="sam@example.com"
        )
        order = Order.objects.get(pk=self.order.pk)
        OrderStatusService()._auto_create_invoice(order)
        order.refresh_from_db()
        self.assertIsNotNone(order.invoice)
        self.assertTrue(order.invoice.is_paid)  # type: ignore[union-attr]
        self.assertEqual(send_invoice.call_count, 1)

"""Een order met meerdere betalingen wordt volledig en herhaalbaar terugbetaald."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.urls import reverse
from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order
from orders.services.order_cancel import OrderCancelService
from payments.models import Payment, Refund
from payments.refund_service import RefundService
from payments.refund_totals import confirm_order_refunded, refund_summary, remaining_payment_refund


class MultipleRefundTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_local_refund_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("32.70"),
            payment_method="mollie",
            status="cancelled",
        )
        self.first = Payment.objects.create(
            order=self.order, status="paid", amount=Decimal("21.80"), mollie_payment_id="tr_first"
        )
        self.second = Payment.objects.create(
            order=self.order, status="paid", amount=Decimal("10.90"), mollie_payment_id="tr_second"
        )

    def test_annulering_vraagt_alle_betalingen_aan_en_wacht_op_alle_bevestigingen(self) -> None:
        def reserve(payment: Payment, reason: str = "") -> Payment:
            Refund.objects.create(payment=payment, amount=payment.amount, status="queued")
            return payment

        with patch("payments.services.PaymentService") as service:
            service.return_value.create_refund.side_effect = reserve
            self.assertEqual(OrderCancelService().refund_only(self.order), (True, None))
            self.assertEqual(service.return_value.create_refund.call_count, 2)
            OrderCancelService().refund_only(self.order)
            self.assertEqual(service.return_value.create_refund.call_count, 2)
        summary = refund_summary(self.order)
        self.assertEqual(summary["pending_amount"], Decimal("32.70"))
        refund = self.second.refunds.get()
        refund.status = "refunded"
        refund.save(update_fields=["status"])
        confirm_order_refunded(self.order)
        self.assertIsNone(self.order.refunded_at)
        refund = self.first.refunds.get()
        refund.status = "refunded"
        refund.save(update_fields=["status"])
        confirm_order_refunded(self.order)
        self.assertIsNotNone(self.order.refunded_at)

    def test_retry_behandelt_alleen_ontbrekende_betaling(self) -> None:
        Refund.objects.create(payment=self.second, amount=self.second.amount, status="refunded")
        with patch("payments.services.PaymentService") as service:
            self.assertTrue(OrderCancelService().refund_only(self.order)[0])
            self.assertEqual(service.return_value.create_refund.call_count, 1)
            self.assertEqual(service.return_value.create_refund.call_args.args[0], self.first)
        self.assertEqual(remaining_payment_refund(self.second), Decimal("0"))

    def test_een_fout_verhindert_andere_betaling_niet_en_is_zichtbaar(self) -> None:
        def reserve(payment: Payment, reason: str = "") -> Payment:
            if payment == self.second:
                raise ValueError("provider niet bereikbaar")
            Refund.objects.create(payment=payment, amount=payment.amount, status="queued")
            return payment

        with (
            patch("payments.services.PaymentService") as service,
            patch.object(OrderCancelService, "_send_failure_mail"),
        ):
            service.return_value.create_refund.side_effect = reserve
            success, error = OrderCancelService().refund_only(self.order)
        self.assertFalse(success)
        self.assertIn("provider", error or "")
        self.assertTrue(self.first.refunds.exists())
        self.assertIn("provider", refund_summary(self.order)["last_error"]["message"])

    @patch("payments.refund_service.MollieClient")
    def test_contante_deelrefund_wordt_afgetrokken_en_directe_bevestiging_verwerkt(
        self, client: MagicMock
    ) -> None:
        Refund.objects.create(payment=self.first, amount=self.first.amount, status="refunded")
        Refund.objects.create(
            payment=self.second,
            amount=Decimal("3"),
            status="refunded",
            metadata={"method": "contant"},
        )
        remote = client.return_value.payments.get.return_value
        remote.refunds.list.return_value = []
        remote.refunds.create.return_value = MagicMock(id="re_rest", status="refunded")
        refund = RefundService(self.tenant).initiate(self.second)
        self.assertEqual(refund.amount, Decimal("7.90"))
        self.assertEqual(remote.refunds.create.call_args.args[0]["amount"]["value"], "7.90")
        self.order.refresh_from_db()
        self.assertIsNotNone(self.order.refunded_at)

    @patch("payments.refund_service.MollieClient")
    def test_eerdere_voltooide_providerrefund_wordt_niet_opnieuw_geadopteerd(
        self, client: MagicMock
    ) -> None:
        Refund.objects.create(
            payment=self.second, amount=Decimal("3"), status="refunded", mollie_refund_id="re_old"
        )
        remote = client.return_value.payments.get.return_value
        remote.refunds.list.return_value = [
            MagicMock(id="re_old", status="refunded", amount={"currency": "EUR", "value": "3.00"})
        ]
        remote.refunds.create.return_value = MagicMock(id="re_new", status="queued")
        refund = RefundService(self.tenant).initiate(self.second)
        self.assertEqual(refund.amount, Decimal("7.90"))
        self.assertEqual(refund.mollie_refund_id, "re_new")

    def test_detail_en_annuleermodal_tonen_volledige_betaal_en_refundbedragen(self) -> None:
        self.assertIsNone(self.order.payment_difference)
        Refund.objects.create(payment=self.first, amount=self.first.amount, status="queued")
        Refund.objects.create(payment=self.second, amount=self.second.amount, status="queued")
        response = self.client.get(reverse("orders:detail", args=[self.order.pk]))
        self.assertContains(response, "In behandeling")
        self.assertContains(response, "€ 32,70")
        self.assertNotContains(response, "€ 10,90")
        self.assertTemplateUsed(response, "orders/detail/_refund_status.html")

    def test_retry_bedrag_telt_lopende_refund_niet_opnieuw(self) -> None:
        Refund.objects.create(payment=self.first, amount=self.first.amount, status="queued")
        Refund.objects.create(payment=self.second, amount=self.second.amount, status="failed")
        self.assertEqual(refund_summary(self.order)["retryable_amount"], Decimal("10.90"))
        response = self.client.get(reverse("orders:detail", args=[self.order.pk]))
        self.assertContains(response, "Probeer opnieuw (€ 10,90)")

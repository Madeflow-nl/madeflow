"""Na een terugstorting van het verschil klopt wat orderdetail, pakbon en bakker-mail zeggen."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

from django.urls import reverse
from django.utils import timezone

from core.test_base import TwoTenantTestCase
from notifications.refund import send_refund_failed_to_owner
from orders.models import Order
from payments.models import Payment, Refund
from payments.refund_service import RefundService
from payments.refund_totals import refund_summary


class VerschilReadSideTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_local_refund_key"
        self.tenant.notification_email = "bakker@example.test"
        self.tenant.save(update_fields=["mollie_api_key", "notification_email"])
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("21.50"),
            payment_method="mollie",
            status="ready_pickup",
        )
        self.betaling = Payment.objects.create(
            order=self.order, status="paid", amount=Decimal("28.50"), mollie_payment_id="tr_een"
        )

    def _refund(self, status: str, **metadata: str) -> Refund:
        return Refund.objects.create(
            payment=self.betaling, amount=Decimal("7.00"), status=status, metadata=metadata
        )

    def _vers(self) -> Order:
        order: Order = Order.objects.prefetch_related("payments__refunds").get(pk=self.order.pk)
        return order

    def test_voor_terugstorten_staat_terug_te_geven(self) -> None:
        self.assertIn("7.00 terug te geven", self._vers().packing_slip_payment_text)

    def test_na_lopende_of_gelukte_verschil_refund_alleen_betaald(self) -> None:
        refund = self._refund("pending", soort="verschil")
        self.assertEqual(self._vers().payment_difference, None)
        self.assertNotIn("terug te geven", self._vers().packing_slip_payment_text)
        refund.status = "refunded"
        refund.save(update_fields=["status"])
        self.assertEqual(self._vers().mollie_paid_netto, Decimal("21.50"))

    def test_mislukte_verschil_refund_telt_niet(self) -> None:
        self._refund("failed", soort="verschil")
        self.assertIn("7.00 terug te geven", self._vers().packing_slip_payment_text)

    def test_kassa_contant_terug_telt_ook(self) -> None:
        self._refund("refunded", method="contant")
        self.assertIsNone(self._vers().payment_difference)

    def test_annuleringsrefund_telt_niet_als_verschil(self) -> None:
        self._refund("pending")
        self.assertEqual(self._vers().verschil_teruggegeven, Decimal("0"))

    def test_refundblok_toont_lopende_verschil_refund_zonder_nieuwe_startknop(self) -> None:
        self._refund("pending", soort="verschil")
        summary = refund_summary(self._vers())
        self.assertTrue(summary["show_refund_block"])
        self.assertFalse(summary["may_start_refund"])
        response = self.client.get(reverse("orders:detail", args=[self.order.id]))
        self.assertContains(response, "In behandeling")
        self.assertContains(response, "Teruggestort")
        self.assertNotContains(response, reverse("orders:retry_refund", args=[self.order.id]))

    def test_faalmail_bij_verschil_noemt_verschil_en_geen_annulering(self) -> None:
        with patch("notifications.refund.send_email", return_value=True) as send:
            send_refund_failed_to_owner(
                self.order, "saldo te laag", verschil_bedrag=Decimal("7.00")
            )
        context = send.call_args.kwargs["context"]
        self.assertEqual(context["amount"], "7.00")
        self.assertTrue(context["verschil"])

    def test_faalmail_bij_annulering_ongewijzigd(self) -> None:
        with patch("notifications.refund.send_email", return_value=True) as send:
            send_refund_failed_to_owner(self.order, "saldo te laag")
        context = send.call_args.kwargs["context"]
        self.assertEqual(context["amount"], "28.50")
        self.assertNotIn("verschil", context)

    def test_webhook_failed_op_verschil_refund_stuurt_verschilmail(self) -> None:
        refund = self._refund("pending", soort="verschil")
        with patch("notifications.refund.send_refund_failed_to_owner") as mail:
            RefundService(self.tenant)._apply_order_side_effects(refund, "pending", "failed")
        self.assertEqual(mail.call_args.kwargs["verschil_bedrag"], Decimal("7.00"))

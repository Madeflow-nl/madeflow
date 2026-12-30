"""POS-webhook/read-side borging (mollie-pinterminal COMMIT_10).

Point-of-sale gebruikt dezelfde Mollie webhook en payout-sync als QR, maar de
read-side moet POS als pin-omzet tonen in de dagomzet.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.test import RequestFactory
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from kassa.models import KassaTrustedDevice
from orders.models import DailyRevenue, Order, OrderCreatedVia, OrderLine
from orders.models.location import PickupLocation
from orders.services.daily_revenue import generate_daily_revenue
from payments.models import MolliePayout, MollieTerminal, Payment, TenantPaymentSettings
from payments.payout_sync import sync_payouts_for_tenant
from payments.services import PaymentService
from payments.services_terminal import POS_METHOD
from payments.services_terminal_intent import reserve_pos_intent
from payments.views import webhook_view

_CLIENT = "payments.services.MollieClient"
_PAYOUT_CLIENT = "payments.payout_sync.MollieClient"


def _page(items: list[Any]) -> MagicMock:
    page = MagicMock()
    page.__iter__.side_effect = lambda: iter(items)
    page.has_next.return_value = False
    return page


class PosWebhookReadSideTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_pos_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")

    def _counter_order(self, *, status: str = "processing") -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            order_number="POS-001",
            order_date=timezone.make_aware(datetime(2026, 6, 16, 10, 0)),
            total=Decimal("12.50"),
            total_tax=Decimal("1.03"),
            status=status,
            payment_method="mollie",
            fulfilment_type="counter",
            created_via=OrderCreatedVia.KASSA,
        )
        OrderLine.objects.create(
            order=order,
            product=None,
            line_description="Toonbank",
            quantity=1,
            unit_price=Decimal("11.47"),
            total_price=Decimal("11.47"),
            total_tax=Decimal("1.03"),
            tax_rate=Decimal("0.0900"),
        )
        return order

    def _payment(self, order: Order, *, status: str = "pending") -> Payment:
        return Payment.objects.create(
            order=order,
            amount=order.total,
            status=status,
            method=POS_METHOD,
            mollie_payment_id="tr_pos_webhook",
        )

    def _mollie_payment(self, *, status: str) -> MagicMock:
        mollie_payment = MagicMock()
        mollie_payment.id = "tr_pos_webhook"
        mollie_payment.status = status
        mollie_payment.method = POS_METHOD
        mollie_payment.paid_at = "2026-06-16T10:00:00+00:00" if status == "paid" else None
        return mollie_payment

    @patch(_CLIENT)
    def test_pos_paid_webhook_betaalt_counter_order(self, mock_client_cls: MagicMock) -> None:
        order = self._counter_order()
        self._payment(order)
        client = MagicMock()
        client.payments.get.return_value = self._mollie_payment(status="paid")
        mock_client_cls.return_value = client

        payment = PaymentService(tenant=self.tenant).process_webhook("tr_pos_webhook")

        payment.refresh_from_db()
        self.assertEqual(payment.status, "paid")
        self.assertEqual(payment.method, POS_METHOD)
        self.assertIsNotNone(payment.paid_at)
        order.refresh_from_db()
        self.assertEqual(order.status, "completed")
        self.assertEqual(order.payment_method, "mollie")

    @patch(_CLIENT)
    def test_pos_failed_webhook_betaalt_niet(self, mock_client_cls: MagicMock) -> None:
        order = self._counter_order()
        self._payment(order)
        client = MagicMock()
        client.payments.get.return_value = self._mollie_payment(status="failed")
        mock_client_cls.return_value = client

        payment = PaymentService(tenant=self.tenant).process_webhook("tr_pos_webhook")

        payment.refresh_from_db()
        self.assertEqual(payment.status, "failed")
        order.refresh_from_db()
        self.assertNotEqual(order.status, "completed")

    @patch(_CLIENT)
    def test_pos_webhook_is_idempotent(self, mock_client_cls: MagicMock) -> None:
        order = self._counter_order(status="completed")
        payment = self._payment(order, status="paid")
        client = MagicMock()
        client.payments.get.return_value = self._mollie_payment(status="paid")
        mock_client_cls.return_value = client

        result = PaymentService(tenant=self.tenant).process_webhook("tr_pos_webhook")

        self.assertEqual(result.pk, payment.pk)
        self.assertEqual(Payment.objects.filter(mollie_payment_id="tr_pos_webhook").count(), 1)
        order.refresh_from_db()
        self.assertEqual(order.status, "completed")

    @patch(_CLIENT)
    def test_late_webhook_adopteert_intentie_na_responseverlies(
        self, mock_client_cls: MagicMock
    ) -> None:
        order = self._counter_order()
        terminal = MollieTerminal.objects.create(
            tenant=self.tenant,
            location=self.location,
            mollie_terminal_id="term_response_loss",
        )
        KassaTrustedDevice.objects.create(
            tenant=self.tenant,
            user=self.user,
            device_token_hash="response-loss-device",
            selected_terminal=terminal,
        )
        key = str(uuid4())
        reservation = reserve_pos_intent(
            tenant=self.tenant,
            order=order,
            terminal=terminal,
            amount=order.total,
            idempotency_key=key,
        )
        remote = self._mollie_payment(status="paid")
        remote.id = "tr_pos_response_loss"
        remote.metadata = {
            "payment_intent_id": reservation.payment.pk,
            "payment_intent_key": key,
        }
        client = MagicMock()
        client.payments.get.return_value = remote
        mock_client_cls.return_value = client
        request = RequestFactory().post("/api/payments/webhook/", {"id": remote.id})
        request.tenant = self.tenant  # type: ignore[attr-defined]

        response = webhook_view(request)

        self.assertEqual(response.status_code, 200)
        reservation.payment.refresh_from_db()
        self.assertEqual(reservation.payment.mollie_payment_id, remote.id)
        self.assertEqual(reservation.payment.status, "paid")
        order.refresh_from_db()
        self.assertEqual(order.status, "completed")

    @patch(_CLIENT)
    def test_onbekend_id_zonder_open_intentie_vraagt_mollie_niets(
        self, mock_client_cls: MagicMock
    ) -> None:
        """M-06: een anonieme webhook met een verzonnen id kost geen Mollie-call."""
        request = RequestFactory().post("/api/payments/webhook/", {"id": "tr_verzonnen"})
        request.tenant = self.tenant  # type: ignore[attr-defined]

        response = webhook_view(request)

        self.assertEqual(response.status_code, 200)
        mock_client_cls.return_value.payments.get.assert_not_called()

    def test_pos_telt_als_mollie_in_dagomzet_breakdown(self) -> None:
        """De terminal is Mollie: de omzet hoort op de tussenrekening, niet op de kas."""
        order = self._counter_order(status="completed")
        completed_at = timezone.make_aware(datetime(2026, 6, 16, 10, 5))
        order.completed_at = completed_at
        order.save(update_fields=["completed_at", "updated_at"])
        self._payment(order, status="paid")

        generate_daily_revenue(self.tenant, date(2026, 6, 16))

        revenue = DailyRevenue.objects.get(tenant=self.tenant)
        self.assertEqual(revenue.payment_breakdown, [{"method": "mollie", "amount": "12.50"}])

    @patch(_PAYOUT_CLIENT)
    def test_pos_matcht_in_mollie_payout(self, mock_client_cls: MagicMock) -> None:
        settings, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        settings.mollie_settlements_token = "access_test"
        settings.save(update_fields=["mollie_settlements_token"])
        order = self._counter_order(status="completed")
        paid_at = timezone.make_aware(datetime(2026, 6, 16, 10, 5))
        Payment.objects.create(
            order=order,
            amount=order.total,
            status="paid",
            method=POS_METHOD,
            mollie_payment_id="tr_pos_webhook",
            paid_at=paid_at,
        )
        payment = MagicMock()
        payment.id = "tr_pos_webhook"
        payment.settlement_amount = {"value": "12.50"}
        settlement = MagicMock()
        settlement.id = "stl_pos"
        settlement.status = MolliePayout.STATUS_PAIDOUT
        settlement.settled_at = "2026-06-17T12:00:00+00:00"
        settlement.amount = {"value": "12.50"}
        settlement.periods = {}
        settlement.payments.list.return_value = _page([payment])
        settlement.refunds.list.return_value = _page([])
        settlement.chargebacks.list.return_value = _page([])
        client = MagicMock()
        client.settlements.list.return_value = _page([settlement])
        mock_client_cls.return_value = client

        result = sync_payouts_for_tenant(self.tenant)

        self.assertEqual(result.unmatched_payments, 0)
        payout = MolliePayout.objects.get(tenant=self.tenant, settlement_id="stl_pos")
        self.assertEqual(payout.periods["matched_days"]["2026-06-16"]["amount"], "12.50")
        self.assertEqual(payout.periods["reconciliation"]["matched_settlement"], "12.50")

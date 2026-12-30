"""Losse bon via QR, pin en bitcoin, en geen herinneringsmail voor een hangende losse bon.

Fixture en contant/QR: ``kassa/tests_losse_bon.py``; feature-doc:
``docs/features/kassa-upsell-gefactureerd.md``.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.core import mail
from django.test import override_settings
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from kassa.models import KassaTrustedDevice
from kassa.services.bitcoin_sale import start_bitcoin_sale
from kassa.services.checkout import cancel_qr_sale, start_qr_sale
from kassa.services.pin_sale import start_pin_sale
from kassa.tests_losse_bon import _LosseBonFixture
from notifications.management.commands.send_order_reminders import Command as ReminderCommand
from orders.models import Order, OrderCreatedVia
from orders.services.losse_bon import losse_bon_voor
from orders.services.order_status import OrderStatusService
from payments.models import MollieTerminal, Payment, TenantPaymentSettings


@override_settings(MOLLIE_API_KEY="test_mock_key", ALLOWED_HOSTS=["*"])
class LosseBonOnlineBetaalpadenTests(_LosseBonFixture, MadeFlowTestCase):
    """QR, pin en bitcoin maken de onbetaalde counter-order ook op naam van de klant."""

    def setUp(self) -> None:
        super().setUp()
        self._setup_losse_bon()
        self.tenant.mollie_api_key = "test_mock_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        self.bon = losse_bon_voor(self.tenant, self.afhaal.pk)

    def _mollie(self, mock_cls: MagicMock) -> None:
        created = MagicMock()
        created.id = "tr_losse_bon"
        created.checkout_url = "https://checkout.mollie.test/abc"
        client = MagicMock()
        client.payments.create.return_value = created
        mock_cls.return_value = client

    def _assert_losse_bon(self, order: Order) -> None:
        self.assertEqual(order.fulfilment_type, "counter")
        self.assertEqual(order.customer, self.klant)
        self.assertEqual(order.notes, "Extra bij KRS-TEST-2077")
        self.assertEqual(order.lines.get().unit_price, Decimal("5.00"))
        self.assertEqual(mail.outbox, [])

    @patch("payments.services.MollieClient")
    def test_pin(self, mock_cls: MagicMock) -> None:
        self._mollie(mock_cls)
        terminal = MollieTerminal.objects.create(
            tenant=self.tenant, location=self.location, mollie_terminal_id="term_1"
        )
        device = KassaTrustedDevice.objects.create(
            tenant=self.tenant,
            user=self.user,
            device_token_hash="hash",
            selected_terminal=terminal,
        )
        result = start_pin_sale(
            tenant=self.tenant,
            device=device,
            lines=self._lines(2),
            idempotency_key=uuid4(),
            webhook_url="https://kassa.test/api/payments/webhook/",
            losse_bon=self.bon,
        )
        self._assert_losse_bon(result.order)

    @patch("payments.services.MollieClient")
    def test_qr(self, mock_cls: MagicMock) -> None:
        self._mollie(mock_cls)
        result = start_qr_sale(
            tenant=self.tenant,
            lines=self._lines(2),
            idempotency_key=uuid4(),
            redirect_url="https://kassa.test/betaald/",
            webhook_url="https://kassa.test/api/payments/webhook/",
            losse_bon=self.bon,
        )
        self._assert_losse_bon(result.order)

    @patch(
        "payments.services_btcpay.BtcpayService.lightning_payment_details",
        return_value=("lightning:lnbc1", Decimal("55514.1")),
    )
    @patch("payments.services_btcpay.BtcpayService.create_invoice")
    def test_bitcoin(self, mock_create: MagicMock, _mock_link: MagicMock) -> None:
        settings_obj, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        settings_obj.btcpay_server_url = "https://btcpay.example.nl"
        settings_obj.btcpay_store_id = "store123"
        settings_obj.btcpay_api_key = "token_abc"
        settings_obj.btcpay_webhook_secret = "whsec_xyz"
        settings_obj.save()
        mock_create.side_effect = lambda order, **_kw: (
            Payment.objects.create(
                order=order,
                amount=order.total,
                status="pending",
                method="bitcoin",
                btcpay_invoice_id=f"BTC-{order.pk}",
            ),
            "url",
        )
        result = start_bitcoin_sale(
            tenant=self.tenant,
            lines=self._lines(2),
            idempotency_key=uuid4(),
            redirect_url="https://kassa.test/betaald/",
            losse_bon=self.bon,
        )
        self._assert_losse_bon(result.order)

    @patch("payments.services.MollieClient")
    def test_hangende_losse_bon_krijgt_geen_herinnering(self, mock_cls: MagicMock) -> None:
        """Een afgebroken QR/pin is een pending counter-order mét klant-e-mail."""
        self._mollie(mock_cls)
        order = start_qr_sale(
            tenant=self.tenant,
            lines=self._lines(1),
            idempotency_key=uuid4(),
            redirect_url="https://kassa.test/betaald/",
            webhook_url="https://kassa.test/api/payments/webhook/",
            losse_bon=self.bon,
        ).order
        Order.objects.filter(pk=order.pk).update(
            status="pending",
            created_at=timezone.now() - timedelta(hours=30),
            payment_failed_at=timezone.now() - timedelta(hours=25),
        )
        cmd = ReminderCommand()
        now = timezone.now()
        self.assertNotIn(order, cmd._get_checkout_reminder_orders(now, self.tenant))
        self.assertNotIn(order, cmd._get_payment_reminder_orders(now, self.tenant))


@override_settings(MOLLIE_API_KEY="test_mock_key", ALLOWED_HOSTS=["*"])
class LosseBonGeenStatusmailTests(_LosseBonFixture, MadeFlowTestCase):
    """Een kassabon op een echte klant krijgt geen geannuleerd- of mislukt-mail.

    E2E 15 okt 2026: QR annuleren op de feature-kassa mailde de klant
    "bestelling geannuleerd". "Betaling mislukt" bevat een betaallink: dubbel betalen.
    """

    def setUp(self) -> None:
        super().setUp()
        self._setup_losse_bon()
        self.tenant.mollie_api_key = "test_mock_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        self.bon = losse_bon_voor(self.tenant, self.afhaal.pk)

    @patch("payments.services.MollieClient")
    def _qr_bon(self, mock_cls: MagicMock) -> Order:
        created = MagicMock()
        created.id = "tr_losse_bon"
        created.checkout_url = "https://checkout.mollie.test/abc"
        mock_cls.return_value.payments.create.return_value = created
        return start_qr_sale(
            tenant=self.tenant,
            lines=self._lines(1),
            idempotency_key=uuid4(),
            redirect_url="https://kassa.test/betaald/",
            webhook_url="https://kassa.test/api/payments/webhook/",
            losse_bon=self.bon,
        ).order

    @patch("orders.services._order_status_email.enqueue_order_cancelled")
    def test_qr_annuleren_mailt_klant_niet(self, mock_mail: MagicMock) -> None:
        order = cancel_qr_sale(tenant=self.tenant, order_id=self._qr_bon().pk)
        self.assertEqual(order.status, "cancelled")
        mock_mail.assert_not_called()

    @patch("orders.services._order_status_email.enqueue_payment_failed")
    def test_mislukte_betaling_mailt_klant_niet(self, mock_mail: MagicMock) -> None:
        order = self._qr_bon()
        OrderStatusService().transition(order, "failed", via="system")
        mock_mail.assert_not_called()

    @patch("orders.services._order_status_email.enqueue_order_cancelled")
    def test_webshop_counter_mailt_nog_wel(self, mock_mail: MagicMock) -> None:
        order = self._qr_bon()
        Order.objects.filter(pk=order.pk).update(created_via=OrderCreatedVia.WEBSHOP)
        order.refresh_from_db()
        OrderStatusService().transition(order, "cancelled", via="system")
        mock_mail.assert_called_once()

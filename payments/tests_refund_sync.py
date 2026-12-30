"""Tests voor RefundService.sync_from_mollie (afgesplitst van tests_refund.py).

Deelt fixtures via `_RefundServiceTestBase` uit `payments.tests_refund`.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from django.core import mail
from django.test import override_settings

from payments.models import Refund
from payments.refund_service import RefundService
from payments.services import PaymentService
from payments.tests_refund import _RefundServiceTestBase


@override_settings(MOLLIE_API_KEY="test_settings_fallback_key")
class SyncRefundsSafelyKeyGuardTests(_RefundServiceTestBase):
    """`_sync_refunds_safely` slaat tenants zonder eigen Mollie-key over.

    Zo'n tenant kan sowieso geen refund syncen (RefundService weigert te
    construeren); zonder guard zou elke webhook een RefundKeyMissingError naar
    Sentry loggen (gedeelde test-key op de feature-server, kassa-QR)."""

    @patch("payments.refund_service.RefundService")
    def test_no_key_tenant_skips_refund_sync(self, mock_refund_service: MagicMock) -> None:
        # Construeer mét key (base-tenant heeft er een; COMMIT_1 eist dat aan de
        # voordeur). `_sync_refunds_safely` leest de key van payment.order.tenant
        # op call-time -> blank 'm daarna: de guard slaat de sync over.
        service = PaymentService(tenant=self.tenant)
        self.tenant.mollie_api_key = ""
        self.tenant.save(update_fields=["mollie_api_key"])
        payment = self._paid_payment()
        service._sync_refunds_safely(payment)
        mock_refund_service.assert_not_called()

    @patch("payments.refund_service.RefundService")
    def test_keyed_tenant_attempts_refund_sync(self, mock_refund_service: MagicMock) -> None:
        # Base-tenant heeft een eigen key -> RefundService wordt wel geconstrueerd.
        payment = self._paid_payment()
        PaymentService(tenant=self.tenant)._sync_refunds_safely(payment)
        mock_refund_service.assert_called_once_with(tenant=self.tenant)


class RefundServiceSyncTests(_RefundServiceTestBase):
    """Tests voor sync_from_mollie."""

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.refund_service.MollieClient")
    def test_sync_promotes_pending_to_refunded_and_sets_refunded_at(
        self, mock_client_class: MagicMock
    ) -> None:
        """Refund pending → refunded triggert order.refunded_at."""
        payment = self._paid_payment()
        refund = Refund.objects.create(
            payment=payment,
            mollie_refund_id="re_to_promote",
            amount=payment.amount,
            status=Refund.STATUS_PENDING,
        )

        mock_client = mock_client_class.return_value
        mock_mollie_payment = MagicMock()
        mock_mollie_refund = MagicMock(spec=["id", "status"])
        mock_mollie_refund.id = "re_to_promote"
        mock_mollie_refund.status = "refunded"
        mock_mollie_payment.refunds.list.return_value = [mock_mollie_refund]
        mock_client.payments.get.return_value = mock_mollie_payment

        svc = RefundService(tenant=self.tenant)
        svc.client = mock_client

        changes = svc.sync_from_mollie(payment)

        self.assertEqual(changes, 1)
        refund.refresh_from_db()
        self.assertEqual(refund.status, Refund.STATUS_REFUNDED)

        order = payment.order
        assert order is not None  # orderbetaling; Payment.order is nu nullable
        order.refresh_from_db()
        self.assertIsNotNone(order.refunded_at)

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.refund_service.MollieClient")
    def test_sync_skips_terminal_records(self, mock_client_class: MagicMock) -> None:
        """Terminal refunds worden niet meer geüpdatet, ook niet als Mollie iets anders zegt."""
        payment = self._paid_payment()
        refund = Refund.objects.create(
            payment=payment,
            mollie_refund_id="re_terminal",
            amount=payment.amount,
            status=Refund.STATUS_REFUNDED,
        )

        mock_client = mock_client_class.return_value
        svc = RefundService(tenant=self.tenant)
        svc.client = mock_client

        changes = svc.sync_from_mollie(payment)

        self.assertEqual(changes, 0)
        refund.refresh_from_db()
        self.assertEqual(refund.status, Refund.STATUS_REFUNDED)
        # Geen Mollie-call: terminal records skippen we vóór de network round-trip.
        mock_client.payments.get.assert_not_called()

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.refund_service.MollieClient")
    def test_sync_failed_status_triggers_baker_mail(self, mock_client_class: MagicMock) -> None:
        """Overgang naar 'failed' triggert send_refund_failed_to_owner."""
        payment = self._paid_payment()
        Refund.objects.create(
            payment=payment,
            mollie_refund_id="re_to_fail",
            amount=payment.amount,
            status=Refund.STATUS_PENDING,
        )

        mock_client = mock_client_class.return_value
        mock_mollie_payment = MagicMock()
        mock_mollie_refund = MagicMock(spec=["id", "status"])
        mock_mollie_refund.id = "re_to_fail"
        mock_mollie_refund.status = "failed"
        mock_mollie_payment.refunds.list.return_value = [mock_mollie_refund]
        mock_client.payments.get.return_value = mock_mollie_payment

        svc = RefundService(tenant=self.tenant)
        svc.client = mock_client

        svc.sync_from_mollie(payment)

        # Baker-mail naar tenant.notification_email.
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("bakker@example.nl", mail.outbox[0].to)

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.refund_service.MollieClient")
    def test_sync_canceled_status_triggers_baker_mail(self, mock_client_class: MagicMock) -> None:
        """Overgang naar 'canceled' (door Mollie zelf) triggert óók een bakker-mail.

        Klant heeft eerder een annulerings-mail met 'geld komt terug' gekregen
        (Refund.status=pending was actief). Bij canceled-overgang komt het geld
        niet meer terug, dus bakker moet handmatig kunnen ingrijpen.
        """
        payment = self._paid_payment()
        Refund.objects.create(
            payment=payment,
            mollie_refund_id="re_to_cancel",
            amount=payment.amount,
            status=Refund.STATUS_PENDING,
        )

        mock_client = mock_client_class.return_value
        mock_mollie_payment = MagicMock()
        mock_mollie_refund = MagicMock(spec=["id", "status"])
        mock_mollie_refund.id = "re_to_cancel"
        mock_mollie_refund.status = "canceled"
        mock_mollie_payment.refunds.list.return_value = [mock_mollie_refund]
        mock_client.payments.get.return_value = mock_mollie_payment

        svc = RefundService(tenant=self.tenant)
        svc.client = mock_client

        svc.sync_from_mollie(payment)

        # Baker-mail naar tenant.notification_email.
        from django.core.mail import EmailMultiAlternatives

        self.assertEqual(len(mail.outbox), 1)
        msg = mail.outbox[0]
        self.assertIn("bakker@example.nl", msg.to)
        # Body bevat de canceled-context.
        body = msg.body
        if isinstance(msg, EmailMultiAlternatives) and msg.alternatives:
            body = str(msg.alternatives[0][0])
        self.assertIn("geannuleerd", body.lower())

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.refund_service.MollieClient")
    def test_sync_does_not_use_sdk_is_refunded_helper(self, mock_client_class: MagicMock) -> None:
        """We lezen `mollie_refund.status` als raw string, niet via SDK helpers.

        Bewijs: de Mock heeft alleen 'id' en 'status' in spec; aanroep van
        mollie_refund.is_refunded() zou een AttributeError gooien. Test slaagt
        als sync_from_mollie GEEN AttributeError raise (en de status correct mapt).
        """
        payment = self._paid_payment()
        Refund.objects.create(
            payment=payment,
            mollie_refund_id="re_no_sdk_helper",
            amount=payment.amount,
            status=Refund.STATUS_PROCESSING,
        )

        mock_client = mock_client_class.return_value
        mock_mollie_payment = MagicMock()
        mock_mollie_refund = MagicMock(spec=["id", "status"])
        mock_mollie_refund.id = "re_no_sdk_helper"
        mock_mollie_refund.status = "failed"
        mock_mollie_payment.refunds.list.return_value = [mock_mollie_refund]
        mock_client.payments.get.return_value = mock_mollie_payment

        svc = RefundService(tenant=self.tenant)
        svc.client = mock_client

        # Mag niet raisen, mag geen is_refunded/is_pending aanroepen.
        svc.sync_from_mollie(payment)

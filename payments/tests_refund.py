"""Tests voor RefundService en Refund-model (COMMIT_3)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import TestCase, override_settings
from django.utils import timezone
from mollie.api.error import Error as MollieError

from core.models import Tenant
from customers.models import Customer
from orders.models import Order, PickupLocation
from payments.models import Payment, Refund
from payments.refund_service import (
    MOLLIE_REFUND_STATUS_MAP,
    RefundAlreadyExistsError,
    RefundService,
)
from payments.services import RefundNotAllowedError


class RefundServiceInitTests(TestCase):
    """Tests voor RefundService.__init__ (demo-tenant + tenant-key)."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.tenant.is_demo = False
        self.tenant.mollie_api_key = "test_tenant_refund_key"
        self.tenant.save(update_fields=["is_demo", "mollie_api_key"])

    def test_init_demo_tenant_raises(self) -> None:
        """Demo-tenant wint vóór tenant-key check (volgorde van guards)."""
        self.tenant.is_demo = True
        self.tenant.mollie_api_key = ""  # ook leeg: demo-guard moet eerst raisen.
        self.tenant.save(update_fields=["is_demo", "mollie_api_key"])
        with self.assertRaises(RefundNotAllowedError):
            RefundService(tenant=self.tenant)

    @override_settings(MOLLIE_API_KEY="test_settings_fallback")
    def test_init_without_tenant_key_raises_key_missing(self) -> None:
        """COMMIT_4: refund vereist eigen tenant.mollie_api_key, geen settings-fallback."""
        from payments.refund_service import RefundKeyMissingError

        self.tenant.mollie_api_key = ""
        self.tenant.save(update_fields=["mollie_api_key"])
        with self.assertRaises(RefundKeyMissingError) as ctx:
            RefundService(tenant=self.tenant)
        self.assertIn("eigen Mollie API-key", str(ctx.exception))

    def test_init_key_missing_does_not_instantiate_mollie_client(self) -> None:
        """Geen MollieClient als de tenant-key ontbreekt (mock-spy)."""
        from payments.refund_service import RefundKeyMissingError

        self.tenant.mollie_api_key = ""
        self.tenant.save(update_fields=["mollie_api_key"])
        with patch("payments.refund_service.MollieClient") as mock_client_class:
            with self.assertRaises(RefundKeyMissingError):
                RefundService(tenant=self.tenant)
        mock_client_class.assert_not_called()

    def test_refund_key_missing_is_value_error_subclass(self) -> None:
        """RefundKeyMissingError moet ValueError-subclass zijn voor bestaande except-handlers."""
        from payments.refund_service import RefundKeyMissingError

        self.assertTrue(issubclass(RefundKeyMissingError, ValueError))

    @patch("payments.refund_service.MollieClient")
    def test_init_with_tenant_key_succeeds(self, mock_client: MagicMock) -> None:
        svc = RefundService(tenant=self.tenant)
        self.assertEqual(svc.tenant, self.tenant)


class _RefundServiceTestBase(TestCase):
    """Gedeelde fixtures voor RefundService initiate/sync tests."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.tenant.is_demo = False
        self.tenant.notification_email = "bakker@example.nl"
        self.tenant.notification_preference = "email"
        self.tenant.mollie_api_key = "test_tenant_refund_key"
        self.tenant.save(
            update_fields=[
                "is_demo",
                "notification_email",
                "notification_preference",
                "mollie_api_key",
            ]
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Refund Svc", email="rs@test.nl"
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel RS", type="shop", is_active=True
        )

    def _paid_payment(self, amount: str = "25.00") -> Payment:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="cancelled",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal(amount),
            pickup_date=date(2026, 3, 15),
            pickup_location=self.location,
        )
        return Payment.objects.create(
            order=order,
            amount=Decimal(amount),
            status="paid",
            mollie_payment_id="tr_svc_test",
            paid_at=timezone.now(),
        )


class RefundServiceInitiateTests(_RefundServiceTestBase):
    """Tests voor RefundService.initiate."""

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.refund_service.MollieClient")
    def test_initiate_happy_path_stores_idempotency_key_before_mollie_call(
        self, mock_client_class: MagicMock
    ) -> None:
        """UUID staat in metadata vóór Mollie-call (assert via create-arg)."""
        payment = self._paid_payment()
        mock_client = mock_client_class.return_value
        mock_mollie_payment = MagicMock()
        mock_refund = MagicMock(spec=["id", "status"])
        mock_refund.id = "re_happy_path"
        mock_refund.status = "queued"
        mock_mollie_payment.refunds.create.return_value = mock_refund
        mock_client.payments.get.return_value = mock_mollie_payment

        svc = RefundService(tenant=self.tenant)
        svc.client = mock_client

        refund = svc.initiate(payment, reason="Klant retour")

        self.assertEqual(refund.mollie_refund_id, "re_happy_path")
        self.assertEqual(refund.status, Refund.STATUS_QUEUED)
        self.assertIn("idempotency_key", refund.metadata)

        # Mollie-call krijgt dezelfde idempotency_key mee.
        _, kwargs = mock_mollie_payment.refunds.create.call_args
        self.assertIn("idempotency_key", kwargs)
        self.assertEqual(kwargs["idempotency_key"], refund.metadata["idempotency_key"])

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.refund_service.MollieClient")
    def test_initiate_maps_raw_mollie_status_to_choice(self, mock_client_class: MagicMock) -> None:
        """Raw `mollie_refund.status = 'processing'` mapt naar Refund.STATUS_PROCESSING."""
        payment = self._paid_payment()
        mock_client = mock_client_class.return_value
        mock_mollie_payment = MagicMock()
        mock_refund = MagicMock(spec=["id", "status"])
        mock_refund.id = "re_processing"
        mock_refund.status = "processing"
        mock_mollie_payment.refunds.create.return_value = mock_refund
        mock_client.payments.get.return_value = mock_mollie_payment

        svc = RefundService(tenant=self.tenant)
        svc.client = mock_client

        refund = svc.initiate(payment)
        self.assertEqual(refund.status, Refund.STATUS_PROCESSING)

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.refund_service.MollieClient")
    def test_initiate_mollie_error_sets_failed_and_reraises(
        self, mock_client_class: MagicMock
    ) -> None:
        """Bij MollieError: Refund.status=failed, error in metadata, exception re-raised."""
        payment = self._paid_payment()
        mock_client = mock_client_class.return_value
        mock_mollie_payment = MagicMock()
        mock_mollie_payment.refunds.create.side_effect = MollieError("Insufficient balance")
        mock_client.payments.get.return_value = mock_mollie_payment

        svc = RefundService(tenant=self.tenant)
        svc.client = mock_client

        with self.assertRaises(MollieError):
            svc.initiate(payment, reason="Klant retour")

        refund = Refund.objects.get(payment=payment)
        self.assertEqual(refund.status, Refund.STATUS_FAILED)
        self.assertIn("Insufficient balance", refund.metadata["mollie_error"])

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.refund_service.MollieClient")
    def test_initiate_active_refund_raises(self, mock_client_class: MagicMock) -> None:
        """Tweede initiate op payment met actieve refund raise RefundAlreadyExistsError."""
        payment = self._paid_payment()
        Refund.objects.create(
            payment=payment,
            amount=payment.amount,
            status=Refund.STATUS_QUEUED,
        )
        svc = RefundService(tenant=self.tenant)
        svc.client = mock_client_class.return_value

        with self.assertRaises(RefundAlreadyExistsError):
            svc.initiate(payment)
        # Geen Mollie-call mocked-asserted: het hoort er nooit toe te komen.
        mock_client_class.return_value.payments.get.assert_not_called()

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.refund_service.Payment")
    @patch("payments.refund_service.MollieClient")
    def test_initiate_locks_payment_row_against_concurrent_double_refund(
        self, mock_client_class: MagicMock, mock_payment_cls: MagicMock
    ) -> None:
        """Regressie-guard: initiate lockt de payment-rij (select_for_update)
        vóór de guard/create, zodat gelijktijdige calls serialiseren i.p.v. een
        tweede refund af te vuren. SQLite kan de echte race niet uitvoeren, dus
        we asserten dat de lock daadwerkelijk is bedraad."""
        payment = self._paid_payment()
        mock_client = mock_client_class.return_value
        mock_mollie_payment = MagicMock()
        mock_refund = MagicMock(spec=["id", "status"])
        mock_refund.id = "re_lock"
        mock_refund.status = "queued"
        mock_mollie_payment.refunds.create.return_value = mock_refund
        mock_client.payments.get.return_value = mock_mollie_payment

        svc = RefundService(tenant=self.tenant)
        svc.client = mock_client

        svc.initiate(payment, reason="Klant retour")

        mock_payment_cls.objects.select_for_update.assert_called_once_with(no_key=True)
        mock_payment_cls.objects.select_for_update.return_value.get.assert_called_once_with(
            pk=payment.pk
        )

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.refund_service.MollieClient")
    def test_initiate_adopts_existing_mollie_refund_no_second_refund(
        self, mock_client_class: MagicMock
    ) -> None:
        """Mollie heeft al een niet-mislukte refund (eerdere time-out die wél
        slaagde): initiate adopteert die en vuurt GEEN tweede refund af."""
        payment = self._paid_payment()
        mock_client = mock_client_class.return_value
        mock_mollie_payment = MagicMock()
        existing = MagicMock(spec=["id", "status", "amount"])
        existing.id = "re_existing"
        existing.status = "pending"
        existing.amount = {"currency": "EUR", "value": str(payment.amount)}
        mock_mollie_payment.refunds.list.return_value = [existing]
        mock_client.payments.get.return_value = mock_mollie_payment

        svc = RefundService(tenant=self.tenant)
        svc.client = mock_client

        refund = svc.initiate(payment, reason="Klant retour")

        # Geen tweede Mollie-refund aangemaakt.
        mock_mollie_payment.refunds.create.assert_not_called()
        # Lokaal record adopteert de bestaande Mollie-refund.
        self.assertEqual(refund.mollie_refund_id, "re_existing")
        self.assertEqual(refund.status, Refund.STATUS_PENDING)

    @override_settings(MOLLIE_API_KEY="test_mock_key")
    @patch("payments.refund_service.MollieClient")
    def test_initiate_ignores_failed_mollie_refund_and_creates_new(
        self, mock_client_class: MagicMock
    ) -> None:
        """Een eerdere echt-mislukte Mollie-refund telt niet: een nieuwe poging
        is dan legitiem, dus initiate maakt wél een nieuwe refund aan."""
        payment = self._paid_payment()
        mock_client = mock_client_class.return_value
        mock_mollie_payment = MagicMock()
        failed = MagicMock(spec=["id", "status"])
        failed.id = "re_failed_old"
        failed.status = "failed"
        mock_mollie_payment.refunds.list.return_value = [failed]
        new_refund = MagicMock(spec=["id", "status"])
        new_refund.id = "re_new"
        new_refund.status = "queued"
        mock_mollie_payment.refunds.create.return_value = new_refund
        mock_client.payments.get.return_value = mock_mollie_payment

        svc = RefundService(tenant=self.tenant)
        svc.client = mock_client

        refund = svc.initiate(payment, reason="Klant retour")

        mock_mollie_payment.refunds.create.assert_called_once()
        self.assertEqual(refund.mollie_refund_id, "re_new")


class RefundStatusMapTests(TestCase):
    """Sanity-check op de raw-status mapping."""

    def test_all_mollie_statuses_mapped(self) -> None:
        expected = {"queued", "pending", "processing", "refunded", "failed", "canceled"}
        self.assertEqual(set(MOLLIE_REFUND_STATUS_MAP.keys()), expected)
        for value in MOLLIE_REFUND_STATUS_MAP.values():
            self.assertIn(value, dict(Refund.STATUS_CHOICES))

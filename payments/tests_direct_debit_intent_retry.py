"""Incasso-retry na een door Mollie gemelde mislukking (BTR-2026-0008).

Zie ``docs/features/herhaling-incasso.md``, "Na een mislukte afschrijving".
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch

from payments.models import DirectDebitMandate, Payment
from payments.payment_intent import (
    PaymentIntentAlreadyFailed,
    PaymentIntentConflict,
    mark_payment_intent_submitted,
    reserve_payment_intent,
)
from payments.services_direct_debit import (
    CHARGE_CHARGED,
    CHARGE_NO_MANDATE,
    CHARGE_PENDING_EXISTS,
    charge_invoice_via_mandate,
    process_invoice_direct_debit_webhook,
)
from payments.tests_services_direct_debit_charge import _SERVICE, DirectDebitChargeFixture


class DirectDebitRetryAfterFailureTests(DirectDebitChargeFixture):
    def _eerste_ronde(self, service: MagicMock) -> Payment:
        self.assertEqual(charge_invoice_via_mandate(self.invoice), CHARGE_CHARGED)
        return Payment.objects.get(invoice=self.invoice)

    def _webhook(self, service: MagicMock, *, status: str, failure_reason: str = "") -> None:
        """Laat Mollie de uitkomst melden langs het echte webhookpad."""
        service.client.payments.get.return_value = MagicMock(
            id="tr_recurring1",
            status=status,
            failure_reason=failure_reason,
            details="",
            **{"has_chargebacks.return_value": False},
            metadata={},
        )
        process_invoice_direct_debit_webhook("tr_recurring1", tenant=self.tenant)

    def test_ronde_na_provider_failed_biedt_poging_twee_aan(self) -> None:
        with patch(_SERVICE) as mock_cls:
            service = self._mock(mock_cls)
            eerste = self._eerste_ronde(service)
            self._webhook(service, status="failed", failure_reason="insufficient_funds")
            service.client.payments.create.return_value = MagicMock(id="tr_recurring2")

            uitkomst = charge_invoice_via_mandate(self.invoice)

        self.assertEqual(uitkomst, CHARGE_CHARGED)
        self.assertEqual(service.client.payments.create.call_count, 2)
        tweede_key = service.client.payments.create.call_args.kwargs["idempotency_key"]
        self.assertEqual(tweede_key, f"incasso:factuur:{self.invoice.pk}:poging:2")
        eerste.refresh_from_db()
        self.assertEqual(eerste.status, "failed")
        self.assertEqual(eerste.provider_creation_status, "submitted")
        tweede = Payment.objects.get(invoice=self.invoice, idempotency_key=tweede_key)
        self.assertEqual(tweede.status, "pending")
        self.assertEqual(tweede.provider_creation_status, "submitted")
        self.assertEqual(tweede.mollie_payment_id, "tr_recurring2")
        self.mandate.refresh_from_db()
        self.assertEqual(self.mandate.status, DirectDebitMandate.STATUS_VALID)

    def test_ronde_na_submitted_zonder_uitkomst_blijft_pending_exists(self) -> None:
        with patch(_SERVICE) as mock_cls:
            service = self._mock(mock_cls)
            self._eerste_ronde(service)

            uitkomst = charge_invoice_via_mandate(self.invoice)

        self.assertEqual(uitkomst, CHARGE_PENDING_EXISTS)
        self.assertEqual(service.client.payments.create.call_count, 1)
        self.assertEqual(Payment.objects.filter(invoice=self.invoice).count(), 1)

    def test_na_mandaatfout_volgt_geen_nieuwe_poging(self) -> None:
        with patch(_SERVICE) as mock_cls:
            service = self._mock(mock_cls)
            self._eerste_ronde(service)
            self._webhook(service, status="failed", failure_reason="invalid_mandate")

            uitkomst = charge_invoice_via_mandate(self.invoice)

        self.assertEqual(uitkomst, CHARGE_NO_MANDATE)
        self.assertEqual(service.client.payments.create.call_count, 1)
        self.assertEqual(Payment.objects.filter(invoice=self.invoice).count(), 1)
        self.mandate.refresh_from_db()
        self.assertEqual(self.mandate.status, DirectDebitMandate.STATUS_REVOKED)

    def test_twee_rondes_na_failed_maken_samen_een_poging_twee(self) -> None:
        """Misbruik: twee cron-runs kort na elkaar bouwen dezelfde sleutel; één create."""
        with patch(_SERVICE) as mock_cls:
            service = self._mock(mock_cls)
            self._eerste_ronde(service)
            self._webhook(service, status="failed", failure_reason="insufficient_funds")
            service.client.payments.create.return_value = MagicMock(id="tr_recurring2")

            self.assertEqual(charge_invoice_via_mandate(self.invoice), CHARGE_CHARGED)
            self.assertEqual(charge_invoice_via_mandate(self.invoice), CHARGE_PENDING_EXISTS)

        self.assertEqual(service.client.payments.create.call_count, 2)
        self.assertEqual(Payment.objects.filter(invoice=self.invoice).count(), 2)

    def test_ronde_na_expired_biedt_ook_een_nieuwe_poging_aan(self) -> None:
        with patch(_SERVICE) as mock_cls:
            service = self._mock(mock_cls)
            self._eerste_ronde(service)
            self._webhook(service, status="expired")
            service.client.payments.create.return_value = MagicMock(id="tr_recurring2")

            uitkomst = charge_invoice_via_mandate(self.invoice)

        self.assertEqual(uitkomst, CHARGE_CHARGED)
        self.assertEqual(service.client.payments.create.call_count, 2)

    def test_verbruikte_pogingen_van_andere_tenant_tellen_niet_mee(self) -> None:
        """Tenant-isolatie: de telling kijkt alleen naar intenties van deze tenant."""
        Payment.objects.create(
            intent_tenant_id=self.tenant.pk + 1000,
            invoice=self.invoice,
            amount=Decimal("48.60"),
            method="directdebit",
            status="failed",
            idempotency_key="vreemd:poging:1",
            provider_creation_status="submitted",
        )
        with patch(_SERVICE) as mock_cls:
            service = self._mock(mock_cls)
            self.assertEqual(charge_invoice_via_mandate(self.invoice), CHARGE_CHARGED)

        key = service.client.payments.create.call_args.kwargs["idempotency_key"]
        self.assertEqual(key, f"incasso:factuur:{self.invoice.pk}:poging:1")


class AdoptFailedIntentTests(DirectDebitChargeFixture):
    def test_adoptie_van_een_mislukte_sleutel_weigert(self) -> None:
        reservation = reserve_payment_intent(
            tenant=self.tenant,
            invoice=self.invoice,
            amount=Decimal("48.60"),
            method="directdebit",
            idempotency_key="incasso:test:poging:1",
        )
        mark_payment_intent_submitted(reservation.payment)
        Payment.objects.filter(pk=reservation.payment.pk).update(status="failed")

        with self.assertRaises(PaymentIntentAlreadyFailed) as ctx:
            reserve_payment_intent(
                tenant=self.tenant,
                invoice=self.invoice,
                amount=Decimal("48.60"),
                method="directdebit",
                idempotency_key="incasso:test:poging:1",
            )
        self.assertIsInstance(ctx.exception, PaymentIntentConflict)

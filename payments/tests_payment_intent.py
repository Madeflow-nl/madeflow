"""Contracttests voor lokale reservering van providerbetalingen."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.utils import timezone

from core.test_base import TwoTenantTestCase
from orders.models import Invoice, Order, PickupLocation
from payments.models import Payment
from payments.payment_intent import (
    PaymentIntentConflict,
    PaymentIntentReservation,
    mark_payment_intent_ambiguous,
    mark_payment_intent_rejected,
    mark_payment_intent_submitted,
    payment_intent_preflight,
    reserve_payment_intent,
)


class PaymentIntentProtocolTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel intentie")
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("12.50"),
            pickup_date=date(2026, 9, 10),
            pickup_location=location,
        )
        self.invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="INT-2026-1",
            invoice_date=date(2026, 9, 1),
            due_date=date(2026, 9, 15),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.90"),
            total_incl_vat=Decimal("10.90"),
        )

    def _reserve_order(self, key: str = "pos:order:1:attempt:1") -> PaymentIntentReservation:
        return reserve_payment_intent(
            tenant=self.tenant,
            order=self.order,
            amount=Decimal("12.50"),
            method="pointofsale",
            idempotency_key=key,
        )

    def test_reserveert_sleutel_en_tenant_voor_providercall(self) -> None:
        reservation = self._reserve_order()

        self.assertTrue(reservation.created)
        self.assertEqual(reservation.payment.intent_tenant_id, self.tenant.pk)
        self.assertEqual(reservation.payment.provider_creation_status, "reserved")
        self.assertEqual(reservation.payment.idempotency_key, "pos:order:1:attempt:1")
        self.assertIsNone(reservation.payment.mollie_payment_id)

    def test_dezelfde_sleutel_adopteert_dezelfde_intentie(self) -> None:
        first = self._reserve_order()
        second = self._reserve_order()

        self.assertFalse(second.created)
        self.assertEqual(second.payment.pk, first.payment.pk)

    def test_zelfde_sleutel_met_andere_payload_weigert(self) -> None:
        self._reserve_order()

        with self.assertRaises(PaymentIntentConflict):
            reserve_payment_intent(
                tenant=self.tenant,
                invoice=self.invoice,
                amount=Decimal("10.90"),
                method="directdebit",
                idempotency_key="pos:order:1:attempt:1",
            )

    def test_tweede_levende_intentie_voor_zelfde_doel_weigert(self) -> None:
        self._reserve_order()

        with self.assertRaises(PaymentIntentConflict):
            self._reserve_order("pos:order:1:attempt:2")

    def test_ambigue_intentie_blijft_adopteerbaar(self) -> None:
        first = self._reserve_order()
        mark_payment_intent_ambiguous(first.payment)

        second = self._reserve_order()

        self.assertFalse(second.created)
        self.assertEqual(second.payment.provider_creation_status, "ambiguous")

    def test_definitieve_afwijzing_opent_nieuwe_poging(self) -> None:
        first = self._reserve_order()
        mark_payment_intent_rejected(first.payment)

        second = self._reserve_order("pos:order:1:attempt:2")

        self.assertTrue(second.created)
        first.payment.refresh_from_db()
        self.assertEqual(first.payment.status, "failed")
        self.assertEqual(first.payment.provider_creation_status, "rejected")

    def test_provideracceptatie_heeft_eigen_status(self) -> None:
        reservation = self._reserve_order()
        mark_payment_intent_submitted(reservation.payment)

        reservation.payment.refresh_from_db()
        self.assertEqual(reservation.payment.provider_creation_status, "submitted")
        self.assertEqual(reservation.payment.status, "pending")

    def test_leeg_of_dubbel_doel_weigert_voor_schrijven(self) -> None:
        with self.assertRaises(ValueError):
            reserve_payment_intent(
                tenant=self.tenant,
                amount=Decimal("1.00"),
                method="ideal",
                idempotency_key="doeltest",
            )
        with self.assertRaises(ValueError):
            reserve_payment_intent(
                tenant=self.tenant,
                order=self.order,
                invoice=self.invoice,
                amount=Decimal("1.00"),
                method="ideal",
                idempotency_key="doeltest",
            )
        self.assertFalse(Payment.objects.filter(idempotency_key="doeltest").exists())

    def test_cross_tenant_doel_weigert(self) -> None:
        with self.assertRaises(PaymentIntentConflict):
            reserve_payment_intent(
                tenant=self.other_tenant,
                order=self.order,
                amount=Decimal("12.50"),
                method="pointofsale",
                idempotency_key="vreemde-tenant",
            )

    def test_database_bewaakt_levende_order_en_factuurintentie(self) -> None:
        self._reserve_order()
        reserve_payment_intent(
            tenant=self.tenant,
            invoice=self.invoice,
            amount=Decimal("10.90"),
            method="directdebit",
            idempotency_key="incasso:invoice:1:attempt:1",
        )

        with self.assertRaises(IntegrityError), transaction.atomic():
            Payment.objects.create(
                intent_tenant_id=self.tenant.pk,
                order=self.order,
                amount=Decimal("12.50"),
                method="pointofsale",
                status="pending",
                idempotency_key="andere-order-key",
                provider_creation_status="reserved",
            )
        with self.assertRaises(IntegrityError), transaction.atomic():
            Payment.objects.create(
                intent_tenant_id=self.tenant.pk,
                invoice=self.invoice,
                amount=Decimal("10.90"),
                method="directdebit",
                status="pending",
                idempotency_key="andere-factuur-key",
                provider_creation_status="reserved",
            )

    def test_legacybetaling_zonder_nieuwe_velden_blijft_geldig(self) -> None:
        payment = Payment.objects.create(
            order=self.order,
            amount=Decimal("12.50"),
            status="pending",
            idempotency_key="legacy-key",
        )

        self.assertIsNone(payment.intent_tenant_id)
        self.assertEqual(payment.provider_creation_status, "")

    def test_preflight_telt_legacy_sleutelbotsing_zonder_sleutel_te_tonen(self) -> None:
        Payment.objects.create(
            order=self.order,
            amount=Decimal("12.50"),
            status="failed",
            idempotency_key="dezelfde-legacy-key",
        )
        Payment.objects.create(
            order=self.order,
            amount=Decimal("12.50"),
            status="failed",
            idempotency_key="dezelfde-legacy-key",
        )

        result = payment_intent_preflight()

        self.assertEqual(result.legacy_key_collisions, 1)
        self.assertEqual(result.tenant_binding_mismatches, 0)

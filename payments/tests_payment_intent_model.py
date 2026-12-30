"""Databasecontracten voor nieuwe, nullable providerintenties."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from django.db import IntegrityError, transaction
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Invoice, Order, PickupLocation
from payments.models import Payment


class PaymentIntentModelTests(MadeFlowTestCase):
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
            invoice_number="INT-MODEL-1",
            invoice_date=date(2026, 9, 1),
            due_date=date(2026, 9, 15),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.90"),
            total_incl_vat=Decimal("10.90"),
        )

    def _intent(self, **overrides: Any) -> Payment:
        values: dict[str, Any] = {
            "intent_tenant_id": self.tenant.pk,
            "order": self.order,
            "amount": Decimal("12.50"),
            "method": "pointofsale",
            "status": "pending",
            "idempotency_key": "model-key-1",
            "provider_creation_status": Payment.PROVIDER_CREATION_RESERVED,
        }
        values.update(overrides)
        return Payment.objects.create(**values)

    def test_legacybetaling_blijft_geldig(self) -> None:
        payment = Payment.objects.create(
            order=self.order,
            amount=Decimal("12.50"),
            status="pending",
            idempotency_key="legacy-key",
        )

        self.assertIsNone(payment.intent_tenant_id)
        self.assertEqual(payment.provider_creation_status, "")

    def test_nieuwe_intentie_heeft_tenant_en_sleutel_nodig(self) -> None:
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._intent(intent_tenant_id=None)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._intent(idempotency_key=None)

    def test_een_levende_intentie_per_order(self) -> None:
        self._intent()
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._intent(idempotency_key="model-key-2")

    def test_een_levende_intentie_per_factuur(self) -> None:
        self._intent(
            order=None,
            invoice=self.invoice,
            amount=Decimal("10.90"),
            method="directdebit",
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._intent(
                order=None,
                invoice=self.invoice,
                amount=Decimal("10.90"),
                method="directdebit",
                idempotency_key="model-key-2",
            )

    def test_sleutel_is_uniek_per_tenant(self) -> None:
        self._intent(status="failed")
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._intent(
                order=None,
                invoice=self.invoice,
                amount=Decimal("10.90"),
                method="directdebit",
                status="failed",
            )

    def test_definitief_gefaald_blokkeert_nieuwe_poging_niet(self) -> None:
        self._intent(
            status="failed",
            provider_creation_status=Payment.PROVIDER_CREATION_REJECTED,
        )
        tweede = self._intent(idempotency_key="model-key-2")
        self.assertEqual(tweede.status, "pending")

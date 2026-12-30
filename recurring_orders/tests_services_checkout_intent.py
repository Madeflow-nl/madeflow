"""Contracttests voor de duurzame herhaalintentie uit de webshop-checkout."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from orders.models import Order, PickupLocation
from recurring_orders.management.commands.generate_recurring_orders import Command, _process_tenant
from recurring_orders.models import (
    INTENT_STATUS_ACTIVATED,
    INTENT_STATUS_PENDING,
    INTENT_STATUS_REJECTED,
    OrderSchedule,
    RecurringCheckoutIntent,
)
from recurring_orders.services.checkout_intent import (
    CheckoutIntentValidationError,
    activate_checkout_intent,
    reject_checkout_intent,
    save_checkout_intent,
)


class RecurringCheckoutIntentTests(TwoTenantTestCase):
    """Tenantbinding, idempotentie en terminale toestandsovergangen."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", address="Teststraat 1"
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("9.00"),
            total_tax=Decimal("0.74"),
            fulfilment_type="pickup",
            pickup_date=timezone.localdate() + timedelta(days=7),
            pickup_location=self.location,
        )
        assert self.order.pickup_date is not None
        self.start_date = self.order.pickup_date + timedelta(days=7)

    def _save(self, **overrides: Any) -> RecurringCheckoutIntent:
        values: dict[str, Any] = {
            "tenant": self.tenant,
            "source_order": self.order,
            "frequency": "weekly",
            "weekday_mask": [],
            "interval_days": None,
            "start_date": self.start_date,
            "payment_method": "direct_debit",
            "actor_user": self.user,
        }
        values.update(overrides)
        return save_checkout_intent(**values)

    def _schedule(self) -> OrderSchedule:
        return OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.order,
            frequency="weekly",
            start_date=self.start_date,
            next_run_date=self.start_date,
            created_by_tenant=False,
        )

    def _raw_intent(self, **overrides: Any) -> RecurringCheckoutIntent:
        values: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "source_order": self.order,
            "frequency": "weekly",
            "start_date": self.start_date,
        }
        values.update(overrides)
        return RecurringCheckoutIntent(**values)

    def test_startdatum_in_het_verleden_wordt_door_de_service_geweigerd(self) -> None:
        """Service-vangnet naast de serializer; bij activatie geldt de regel niet meer."""
        gisteren = timezone.localdate() - timedelta(days=1)
        Order.objects.filter(pk=self.order.pk).update(pickup_date=gisteren - timedelta(days=7))
        self.order.refresh_from_db()

        with self.assertRaises(CheckoutIntentValidationError) as ctx:
            self._save(start_date=gisteren)
        self.assertIn("De vaste dag mag niet in het verleden liggen.", str(ctx.exception))
        self.assertEqual(RecurringCheckoutIntent.objects.count(), 0)

    def test_bezorgbestelling_mag_een_intentie_dragen(self) -> None:
        """De intentie weigerde tot 8 sep 2026 elke bezorging; nu telt de bezorgdatum."""
        bezorgdatum = timezone.localdate() + timedelta(days=7)
        Order.objects.filter(pk=self.order.pk).update(
            fulfilment_type="delivery",
            pickup_date=None,
            pickup_location=None,
            delivery_date=bezorgdatum,
        )
        self.order.refresh_from_db()

        intent = self._save(start_date=bezorgdatum + timedelta(days=7))

        self.assertEqual(intent.source_order_id, self.order.id)
        self.assertEqual(intent.status, INTENT_STATUS_PENDING)

    def test_startdatum_op_de_bezorgdatum_wordt_geweigerd(self) -> None:
        bezorgdatum = timezone.localdate() + timedelta(days=7)
        Order.objects.filter(pk=self.order.pk).update(
            fulfilment_type="delivery",
            pickup_date=None,
            pickup_location=None,
            delivery_date=bezorgdatum,
        )
        self.order.refresh_from_db()

        with self.assertRaises(CheckoutIntentValidationError) as ctx:
            self._save(start_date=bezorgdatum)
        self.assertNotIn("Startdatum", str(ctx.exception))
        self.assertEqual(RecurringCheckoutIntent.objects.count(), 0)

    def test_toonbankverkoop_mag_geen_intentie_dragen(self) -> None:
        Order.objects.filter(pk=self.order.pk).update(
            fulfilment_type="counter",
            pickup_date=None,
            pickup_location=None,
        )
        self.order.refresh_from_db()

        with self.assertRaises(CheckoutIntentValidationError):
            self._save()
        self.assertEqual(RecurringCheckoutIntent.objects.count(), 0)

    def test_afhaalbestelling_zonder_afhaalpunt_mag_geen_intentie_dragen(self) -> None:
        Order.objects.filter(pk=self.order.pk).update(pickup_location=None)
        self.order.refresh_from_db()

        with self.assertRaises(CheckoutIntentValidationError):
            self._save()
        self.assertEqual(RecurringCheckoutIntent.objects.count(), 0)

    def test_nieuwe_intentie_is_pending_en_servergebonden(self) -> None:
        intent = self._save()
        self.assertEqual(intent.customer_id, self.customer.id)
        self.assertEqual(intent.status, INTENT_STATUS_PENDING)
        self.assertIsNone(intent.activated_schedule_id)

    def test_vreemde_tenant_en_klant_worden_geweigerd(self) -> None:
        with self.assertRaises(CheckoutIntentValidationError):
            self._save(tenant=self.other_tenant)

        intent = self._raw_intent(customer=self.other_customer)
        with self.assertRaises(ValidationError):
            intent.full_clean()

    def test_one_to_one_blokkeert_tweede_intentie(self) -> None:
        self._save()
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._raw_intent(frequency="monthly").save(force_insert=True)

    def test_opslaan_is_idempotent_en_logt_alleen_echte_create(self) -> None:
        first = self._save()
        second = self._save()
        self.assertEqual(second.pk, first.pk)
        self.assertEqual(
            ActivityLog.objects.filter(action="recurring_checkout_intent_created").count(), 1
        )
        with self.assertRaises(CheckoutIntentValidationError):
            self._save(frequency="monthly")

    def test_ongestructureerde_ritmecombinaties_worden_geweigerd(self) -> None:
        invalid: list[dict[str, Any]] = [
            {"frequency": "specific_weekdays", "weekday_mask": []},
            {"frequency": "custom_interval", "interval_days": None},
            {"frequency": "weekly", "weekday_mask": [1]},
            {"frequency": "weekly", "interval_days": 7},
            {"frequency": "specific_weekdays", "weekday_mask": [1, 1]},
        ]
        for values in invalid:
            with self.subTest(values=values), self.assertRaises(CheckoutIntentValidationError):
                self._save(**values)

    def test_activated_koppelt_schedule_en_is_idempotent(self) -> None:
        intent = self._save()
        schedule = self._schedule()
        activated = activate_checkout_intent(intent, schedule)
        first_timestamp = activated.activated_at
        repeated = activate_checkout_intent(activated, schedule)
        self.assertEqual(repeated.status, INTENT_STATUS_ACTIVATED)
        self.assertEqual(repeated.activated_schedule_id, schedule.id)
        self.assertIsNotNone(first_timestamp)
        self.assertEqual(repeated.activated_at, first_timestamp)
        with self.assertRaises(CheckoutIntentValidationError):
            reject_checkout_intent(repeated)

    def test_rejected_is_terminaal_en_idempotent(self) -> None:
        intent = reject_checkout_intent(self._save())
        first_timestamp = intent.rejected_at
        repeated = reject_checkout_intent(intent)
        self.assertEqual(repeated.status, INTENT_STATUS_REJECTED)
        self.assertIsNotNone(first_timestamp)
        self.assertEqual(repeated.rejected_at, first_timestamp)
        with self.assertRaises(CheckoutIntentValidationError):
            activate_checkout_intent(repeated, self._schedule())

    def test_inconsistente_status_faalt_op_databaseconstraint(self) -> None:
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._raw_intent(status=INTENT_STATUS_ACTIVATED).save(force_insert=True)

    @patch("recurring_orders.management.commands.generate_recurring_orders.generate_due_order")
    def test_pending_intentie_wordt_nooit_door_generator_verwerkt(self, generate: object) -> None:
        self._save()
        _process_tenant(self.tenant, dry_run=True, cmd=Command())
        self.assertEqual(OrderSchedule.objects.count(), 0)
        generate.assert_not_called()  # type: ignore[attr-defined]

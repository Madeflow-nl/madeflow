"""Activatietoestanden van de checkout-intentie (PLAN_VASTE_BESTELLING_ALS_GAST COMMIT_03).

Een gast-intentie (``requires_activation``) wacht na betalen op de klik in de mail
en vervalt als die niet komt. Deze tests leggen de toegestane overgangen en de
databaseconstraint vast. Zie ``docs/features/vaste-bestelling-als-gast.md``.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.db import IntegrityError, transaction
from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, PickupLocation
from recurring_orders.models import (
    INTENT_STATUS_ACTIVATED,
    INTENT_STATUS_AWAITING_ACTIVATION,
    INTENT_STATUS_EXPIRED,
    OrderSchedule,
    RecurringCheckoutIntent,
)
from recurring_orders.services.checkout_intent import (
    CheckoutIntentValidationError,
    activate_checkout_intent,
    expire_intent,
    mark_awaiting_activation,
    reject_checkout_intent,
)


class CheckoutIntentActivationFixture(FrozenTimeMixin, MadeFlowTestCase):
    """Afhaalorder met een gast-intentie; zonder eigen tests."""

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
        self.expires_at = timezone.now() + timedelta(hours=72)

    def _intent(self, **overrides: Any) -> RecurringCheckoutIntent:
        values: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "source_order": self.order,
            "frequency": "weekly",
            "start_date": self.start_date,
            "payment_method": "direct_debit",
            "requires_activation": True,
        }
        values.update(overrides)
        intent = RecurringCheckoutIntent(**values)
        intent.save()
        return intent

    def _schedule(self, *, order: Order | None = None) -> OrderSchedule:
        return OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=order or self.order,
            frequency="weekly",
            start_date=self.start_date,
            next_run_date=self.start_date,
            is_active=False,
            awaiting_confirmation=True,
            created_by_tenant=False,
        )


class CheckoutIntentActivationTests(CheckoutIntentActivationFixture):
    """Overgangen rond ``awaiting_activation`` en ``expired``."""

    def test_betaalde_gastwens_wacht_op_activatie(self) -> None:
        schedule = self._schedule()

        intent = mark_awaiting_activation(self._intent(), schedule, expires_at=self.expires_at)

        self.assertEqual(intent.status, INTENT_STATUS_AWAITING_ACTIVATION)
        self.assertEqual(intent.activated_schedule_id, schedule.pk)
        self.assertEqual(intent.activation_expires_at, self.expires_at)
        self.assertGreaterEqual(len(intent.activation_stamp), 16)
        self.assertIsNone(intent.activated_at)

    def test_wachten_is_idempotent_en_houdt_de_stempel(self) -> None:
        schedule = self._schedule()
        eerste = mark_awaiting_activation(self._intent(), schedule, expires_at=self.expires_at)

        tweede = mark_awaiting_activation(eerste, schedule, expires_at=self.expires_at)

        self.assertEqual(tweede.activation_stamp, eerste.activation_stamp)
        self.assertEqual(tweede.activation_expires_at, eerste.activation_expires_at)

    def test_wachten_met_andere_herhaling_faalt(self) -> None:
        intent = mark_awaiting_activation(
            self._intent(), self._schedule(), expires_at=self.expires_at
        )
        ander = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("9.00"),
        )

        with self.assertRaises(CheckoutIntentValidationError):
            mark_awaiting_activation(
                intent, self._schedule(order=ander), expires_at=self.expires_at
            )

    def test_intentie_zonder_activatieplicht_kan_niet_wachten(self) -> None:
        intent = self._intent(requires_activation=False)

        with self.assertRaises(CheckoutIntentValidationError):
            mark_awaiting_activation(intent, self._schedule(), expires_at=self.expires_at)

    def test_gastwens_wordt_nooit_direct_vanuit_pending_actief(self) -> None:
        """Besluit B3: vóór de klik nooit een actieve herhaling."""
        intent = self._intent()

        with self.assertRaises(CheckoutIntentValidationError):
            activate_checkout_intent(intent, self._schedule())

        intent.refresh_from_db()
        self.assertEqual(intent.status, "pending")

    def test_na_de_klik_wordt_de_wachtende_intentie_actief(self) -> None:
        schedule = self._schedule()
        intent = mark_awaiting_activation(self._intent(), schedule, expires_at=self.expires_at)

        activated = activate_checkout_intent(intent, schedule)

        self.assertEqual(activated.status, INTENT_STATUS_ACTIVATED)
        self.assertIsNotNone(activated.activated_at)

    def test_vervallen_is_terminaal_en_idempotent(self) -> None:
        schedule = self._schedule()
        intent = mark_awaiting_activation(self._intent(), schedule, expires_at=self.expires_at)

        vervallen = expire_intent(intent)
        nog_eens = expire_intent(vervallen)

        self.assertEqual(vervallen.status, INTENT_STATUS_EXPIRED)
        self.assertEqual(nog_eens.status, INTENT_STATUS_EXPIRED)
        self.assertEqual(nog_eens.activated_schedule_id, schedule.pk)

    def test_vervallen_kan_niet_terug_naar_actief(self) -> None:
        """Misbruik: een oude link mag een vervallen wens niet alsnog starten."""
        schedule = self._schedule()
        intent = expire_intent(
            mark_awaiting_activation(self._intent(), schedule, expires_at=self.expires_at)
        )

        with self.assertRaises(CheckoutIntentValidationError):
            activate_checkout_intent(intent, schedule)
        with self.assertRaises(CheckoutIntentValidationError):
            reject_checkout_intent(intent)

    def test_pending_kan_niet_direct_vervallen(self) -> None:
        with self.assertRaises(CheckoutIntentValidationError):
            expire_intent(self._intent())


class CheckoutIntentActivationConstraintTests(CheckoutIntentActivationFixture):
    """De databaseconstraint als laatste vangnet, los van de service."""

    def _raw(self, **overrides: Any) -> None:
        values: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "source_order": self.order,
            "frequency": "weekly",
            "start_date": self.start_date,
            "requires_activation": True,
        }
        values.update(overrides)
        RecurringCheckoutIntent(**values).save(force_insert=True)

    def test_wachtend_met_termijn_en_herhaling_mag(self) -> None:
        self._raw(
            status=INTENT_STATUS_AWAITING_ACTIVATION,
            activated_schedule=self._schedule(),
            activation_expires_at=self.expires_at,
        )

        self.assertEqual(RecurringCheckoutIntent.objects.count(), 1)

    def test_wachtend_zonder_termijn_faalt(self) -> None:
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._raw(status=INTENT_STATUS_AWAITING_ACTIVATION, activated_schedule=self._schedule())

    def test_wachtend_zonder_activatieplicht_faalt(self) -> None:
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._raw(
                status=INTENT_STATUS_AWAITING_ACTIVATION,
                activated_schedule=self._schedule(),
                activation_expires_at=self.expires_at,
                requires_activation=False,
            )

    def test_vervallen_zonder_herhaling_mag(self) -> None:
        self._raw(status=INTENT_STATUS_EXPIRED)

        self.assertEqual(RecurringCheckoutIntent.objects.count(), 1)

    def test_vervallen_met_activatiemoment_faalt(self) -> None:
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._raw(status=INTENT_STATUS_EXPIRED, activated_at=timezone.now())

    def test_actief_zonder_herhaling_faalt(self) -> None:
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._raw(status=INTENT_STATUS_ACTIVATED, activated_at=timezone.now())

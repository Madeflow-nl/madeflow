"""Betaalde gastwens wacht 72 uur op activatie (PLAN_VASTE_BESTELLING_ALS_GAST COMMIT_10).

Na betaald krijgt een gast-intentie een herhaling die inactief klaarstaat, een
termijn van 72 uur na betalen en een stempel voor de activatielink. Nooit via
``request_mandate`` of ``start_mandate_for_schedule`` (besluit B3), dus nooit een
bestaande machtiging hergebruiken en nooit een uitnodigingsmail. Zie
``docs/features/vaste-bestelling-als-gast.md``.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.utils import timezone

from accounts.models import CustomerAccount
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, PickupLocation
from payments.models import DirectDebitMandate, Payment
from recurring_orders.models import (
    INTENT_STATUS_ACTIVATED,
    INTENT_STATUS_AWAITING_ACTIVATION,
    OrderSchedule,
    RecurringCheckoutIntent,
)
from recurring_orders.services.checkout_activation import (
    ACTIVATION_WINDOW,
    handle_checkout_intent_outcome,
)
from recurring_orders.services.checkout_intent import save_checkout_intent

_READY = "recurring_orders.services.mandate.verify_direct_debit_ready"


class GuestActivationFixture(FrozenTimeMixin, MadeFlowTestCase):
    """Betaalde afhaalorder van een gast met een incasso-wens die activatie vraagt."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.direct_debit_enabled = True
        self.tenant.mollie_api_key = "test_key"
        self.tenant.save(update_fields=["direct_debit_enabled", "mollie_api_key"])
        patcher = patch(_READY, return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.paid_at = timezone.now() - timedelta(minutes=5)
        self.order = self._paid_order()
        self.intent = self._intent(self.order)
        self.mandate = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=DirectDebitMandate.STATUS_AWAITING_ACTIVATION,
            mollie_mandate_id="mdt_gast",
            first_payment=self.order.payments.get(),
        )

    def _paid_order(self) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("9.00"),
            fulfilment_type="pickup",
            pickup_date=timezone.localdate() + timedelta(days=4),
            pickup_location=self.location,
        )
        Payment.objects.create(order=order, status="paid", amount=order.total, paid_at=self.paid_at)
        return order

    def _intent(self, order: Order, *, requires_activation: bool = True) -> RecurringCheckoutIntent:
        assert order.pickup_date is not None
        return save_checkout_intent(
            tenant=self.tenant,
            source_order=order,
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=order.pickup_date + timedelta(days=7),
            payment_method="direct_debit",
            actor_user=None,
            requires_activation=requires_activation,
        )


class GuestActivationTests(GuestActivationFixture):
    """Wat er klaarstaat na betalen, en wat er niet gebeurt."""

    def test_herhaling_staat_inactief_klaar_met_termijn_van_72_uur(self) -> None:
        handle_checkout_intent_outcome(self.order.pk, "paid")

        self.intent.refresh_from_db()
        schedule = OrderSchedule.objects.get(template_order=self.order)
        self.assertEqual(self.intent.status, INTENT_STATUS_AWAITING_ACTIVATION)
        self.assertEqual(self.intent.activated_schedule_id, schedule.pk)
        self.assertEqual(self.intent.activation_expires_at, self.paid_at + ACTIVATION_WINDOW)
        self.assertEqual(ACTIVATION_WINDOW, timedelta(hours=72))
        self.assertTrue(self.intent.activation_stamp)
        self.assertFalse(schedule.is_active)
        self.assertFalse(schedule.awaiting_confirmation)
        assert schedule.template is not None
        self.assertEqual(schedule.template.payment_method, "direct_debit")

    def test_nooit_request_mandate_of_uitnodigingsmail(self) -> None:
        """Misbruik (B3): de machtigingstak van de bestaande flow wordt niet gebruikt."""
        with (
            patch("recurring_orders.services.checkout_activation.request_mandate") as aanvraag,
            patch("recurring_orders.services.mandate.start_mandate_for_schedule") as start,
            patch("recurring_orders.services.mandate.send_mandate_invite_mail") as uitnodiging,
            self.captureOnCommitCallbacks(execute=True) as callbacks,
        ):
            handle_checkout_intent_outcome(self.order.pk, "paid")

        aanvraag.assert_not_called()
        start.assert_not_called()
        uitnodiging.assert_not_called()
        self.assertEqual(callbacks, [])

    def test_bestaande_herhaling_en_machtiging_van_de_klant_blijven_onaangeroerd(self) -> None:
        eigen_order = self._paid_order()
        eigen = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=eigen_order,
            frequency="weekly",
            start_date=timezone.localdate() + timedelta(days=10),
            next_run_date=timezone.localdate() + timedelta(days=10),
            created_by_tenant=False,
        )
        DirectDebitMandate.objects.filter(pk=self.mandate.pk).update(first_payment=None)
        echte = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=DirectDebitMandate.STATUS_VALID,
            mollie_mandate_id="mdt_echt",
        )

        handle_checkout_intent_outcome(self.order.pk, "paid")

        eigen.refresh_from_db()
        echte.refresh_from_db()
        self.assertTrue(eigen.is_active)
        self.assertEqual(echte.status, DirectDebitMandate.STATUS_VALID)
        self.assertIsNone(echte.schedule_id)
        self.assertFalse(
            OrderSchedule.objects.filter(template_order=self.order, is_active=True).exists()
        )

    def test_tweede_uitkomst_verandert_niets(self) -> None:
        handle_checkout_intent_outcome(self.order.pk, "paid")
        self.intent.refresh_from_db()
        stempel = self.intent.activation_stamp

        handle_checkout_intent_outcome(self.order.pk, "paid")

        self.intent.refresh_from_db()
        self.assertEqual(self.intent.activation_stamp, stempel)
        self.assertEqual(OrderSchedule.objects.filter(template_order=self.order).count(), 1)

    def test_verstreken_startdatum_schuift_door(self) -> None:
        """Late betaling: afhaaldag en gekozen start liggen al achter ons."""
        Order.objects.filter(pk=self.order.pk).update(
            pickup_date=timezone.localdate() - timedelta(days=8)
        )
        RecurringCheckoutIntent.objects.filter(pk=self.intent.pk).update(
            start_date=timezone.localdate() - timedelta(days=1)
        )

        handle_checkout_intent_outcome(self.order.pk, "paid")

        schedule = OrderSchedule.objects.get(template_order=self.order)
        self.assertGreater(schedule.start_date, timezone.localdate())

    def test_zonder_betaaltijdstip_telt_het_moment_van_verwerken(self) -> None:
        Payment.objects.filter(order=self.order).update(paid_at=None)

        handle_checkout_intent_outcome(self.order.pk, "paid")

        self.intent.refresh_from_db()
        self.assertEqual(self.intent.activation_expires_at, timezone.now() + ACTIVATION_WINDOW)


class LoggedInWithoutMandateTests(GuestActivationFixture):
    """Ingelogd zonder machtiging: na de webhook is de machtiging geldig en loopt het meteen."""

    def test_herhaling_actief_op_de_net_geldige_machtiging(self) -> None:
        from django.contrib.auth.models import User

        user = User.objects.create(username="ingelogd-activatie")
        CustomerAccount.objects.create(user=user, customer=self.customer, tenant=self.tenant)
        order = self._paid_order()
        intent = self._intent(order, requires_activation=False)
        DirectDebitMandate.objects.filter(pk=self.mandate.pk).update(
            status=DirectDebitMandate.STATUS_VALID, first_payment=None
        )

        handle_checkout_intent_outcome(order.pk, "paid")

        intent.refresh_from_db()
        schedule = OrderSchedule.objects.get(template_order=order)
        self.assertEqual(intent.status, INTENT_STATUS_ACTIVATED)
        self.assertTrue(schedule.is_active)
        self.assertIsInstance(intent.activated_at, datetime)


class GuestScheduleIsolationTests(GuestActivationFixture):
    """De gast-herhaling mag geen enkel klantbreed pad van de echte klant raken.

    Regressie (13 sep 2026): met ``awaiting_confirmation=True`` zette
    ``_activeer_meewachtende_herhalingen`` de gast-herhaling aan zodra de eigen
    machtiging van de echte klant geldig werd, en ``withdraw_mandate_request`` en
    ``expire_mandate_requests`` telden hem mee als wachtende aanvraag.
    """

    def test_gast_herhaling_wacht_niet_via_awaiting_confirmation(self) -> None:
        handle_checkout_intent_outcome(self.order.pk, "paid")

        schedule = OrderSchedule.objects.get(template_order=self.order)
        self.assertFalse(schedule.is_active)
        self.assertFalse(schedule.awaiting_confirmation)

    def test_eigen_machtiging_van_de_klant_zet_de_gast_herhaling_niet_aan(self) -> None:
        from recurring_orders.services.mandate import activate_schedule_after_mandate

        handle_checkout_intent_outcome(self.order.pk, "paid")
        eigen_order = self._paid_order()
        eigen = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=eigen_order,
            frequency="weekly",
            start_date=timezone.localdate() + timedelta(days=10),
            next_run_date=timezone.localdate() + timedelta(days=10),
            is_active=False,
            awaiting_confirmation=True,
            created_by_tenant=True,
        )
        eigen_machtiging = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            schedule=eigen,
            status=DirectDebitMandate.STATUS_VALID,
            mollie_mandate_id="mdt_eigen",
        )

        activate_schedule_after_mandate(eigen_machtiging)

        gast = OrderSchedule.objects.get(template_order=self.order)
        eigen.refresh_from_db()
        self.assertTrue(eigen.is_active)
        self.assertFalse(gast.is_active)


class GuestActivationNeedsUsableMandateTests(GuestActivationFixture):
    """Regressie koude blik 13 sep 2026: zonder bruikbare gast-machtiging geen activatiebelofte."""

    def _gevallen(self) -> dict[str, dict[str, object]]:
        return {
            "machtiging mislukt": {"status": DirectDebitMandate.STATUS_FAILED},
            "geen mandaat-id": {"mollie_mandate_id": ""},
        }

    def test_zonder_bruikbare_machtiging_wordt_de_wens_afgewezen(self) -> None:
        for naam, velden in self._gevallen().items():
            with self.subTest(naam):
                RecurringCheckoutIntent.objects.filter(pk=self.intent.pk).update(
                    status="pending", rejected_at=None
                )
                DirectDebitMandate.objects.filter(pk=self.mandate.pk).update(
                    **{
                        "status": DirectDebitMandate.STATUS_AWAITING_ACTIVATION,
                        "mollie_mandate_id": "mdt_gast",
                        **velden,
                    }
                )

                handle_checkout_intent_outcome(self.order.pk, "paid")

                self.intent.refresh_from_db()
                self.assertEqual(self.intent.status, "rejected")
                self.assertFalse(OrderSchedule.objects.filter(template_order=self.order).exists())

    def test_gewone_betaling_zonder_eerste_incassobetaling_wordt_afgewezen(self) -> None:
        DirectDebitMandate.objects.filter(pk=self.mandate.pk).update(first_payment=None)

        handle_checkout_intent_outcome(self.order.pk, "paid")

        self.intent.refresh_from_db()
        self.assertEqual(self.intent.status, "rejected")

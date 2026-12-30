"""Webhook van een eerste incassobetaling uit de checkout (PLAN_VASTE_BESTELLING_ALS_GAST COMMIT_09).

Geldpad en R1. Een betaalde gast-machtiging krijgt alleen het Mollie-id: geen
account, geen actieve herhaling, geen machtigingsmail. Een mislukte eerste
betaling zet de machtiging op ``failed`` en laat de gewone mislukt-mail en de
retry werken. De bestaande bevestigroute blijft zoals hij was. Zie
``docs/features/vaste-bestelling-als-gast.md``.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.utils import timezone

from accounts.models import CustomerAccount
from alerts.models import Alert
from core.test_base import MadeFlowTestCase
from orders.models import Order, PickupLocation
from payments.models import DirectDebitMandate, Payment
from payments.services import PaymentService
from payments.services_direct_debit import is_mandate_first_order
from payments.services_direct_debit_checkout import (
    AWAITING_NO_MANDATE_ID,
    AWAITING_RECORDED,
    fail_checkout_first_payment,
    is_checkout_first_payment,
    record_awaiting_mandate_id,
)
from recurring_orders.models import RecurringCheckoutIntent

_TEST_KEY = "test_aBcD1234567890aBcD1234567890xy"
_CONFIRMED_MAIL = "recurring_orders.services.mandate.send_mandate_confirmed_mail"
_FAILED_MAIL = "orders.services._order_status_email.enqueue"


def _mollie(status: str, mandate_id: str | None = "mdt_gast") -> MagicMock:
    obj = MagicMock()
    obj.id = "tr_first"
    obj.status = status
    obj.method = "ideal"
    obj.paid_at = None
    obj.mandate_id = mandate_id
    obj.amount = {"value": "9.00", "currency": "EUR"}
    obj.amount_refunded = None
    return obj


class CheckoutFirstPaymentWebhookFixture(MadeFlowTestCase):
    """Order uit de checkout met een wachtende gast-machtiging aan de eerste betaling."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = _TEST_KEY
        self.tenant.direct_debit_enabled = True
        self.tenant.save(update_fields=["mollie_api_key", "direct_debit_enabled"])
        location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("9.00"),
            fulfilment_type="pickup",
            pickup_date=timezone.localdate() + timedelta(days=7),
            pickup_location=location,
        )
        RecurringCheckoutIntent.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            source_order=self.order,
            frequency="weekly",
            start_date=timezone.localdate() + timedelta(days=14),
            payment_method="direct_debit",
            requires_activation=True,
        )
        self.payment = Payment.objects.create(
            order=self.order, amount=Decimal("9.00"), status="pending", mollie_payment_id="tr_first"
        )
        self.mandate = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=DirectDebitMandate.STATUS_AWAITING_ACTIVATION,
            first_payment=self.payment,
        )

    def _webhook(self, mollie_payment: Any) -> None:
        service = PaymentService(tenant=self.tenant)
        with patch.object(service, "client") as client:
            client.payments.get.return_value = mollie_payment
            service.process_webhook("tr_first")


class CheckoutFirstPaymentWebhookTests(CheckoutFirstPaymentWebhookFixture):
    """Betaald, mislukt en de afbakening tegen de bevestigroute."""

    def test_gast_betaald_legt_alleen_het_mandaat_id_vast(self) -> None:
        """R1: geen account, geen actieve herhaling, geen machtigingsmail vóór de klik."""
        gebruikers = User.objects.count()

        with patch(_CONFIRMED_MAIL) as bevestigmail:
            self._webhook(_mollie("paid"))

        self.mandate.refresh_from_db()
        self.order.refresh_from_db()
        self.assertEqual(self.mandate.mollie_mandate_id, "mdt_gast")
        self.assertEqual(self.mandate.status, DirectDebitMandate.STATUS_AWAITING_ACTIVATION)
        self.assertIsNone(self.mandate.confirmed_at)
        self.assertEqual(User.objects.count(), gebruikers)
        self.assertFalse(CustomerAccount.objects.filter(customer=self.customer).exists())
        bevestigmail.assert_not_called()
        self.assertEqual(self.order.status, "processing")

    def test_tweede_webhook_verandert_niets_en_een_ander_id_wint_nooit(self) -> None:
        self._webhook(_mollie("paid"))

        uitkomst = record_awaiting_mandate_id(self.payment, _mollie("paid", "mdt_ander"))

        self.mandate.refresh_from_db()
        self.assertEqual(uitkomst, AWAITING_RECORDED)
        self.assertEqual(self.mandate.mollie_mandate_id, "mdt_gast")

    def test_zonder_mandaat_id_van_mollie_mislukt_met_melding(self) -> None:
        uitkomst = record_awaiting_mandate_id(self.payment, _mollie("paid", None))

        self.mandate.refresh_from_db()
        self.assertEqual(uitkomst, AWAITING_NO_MANDATE_ID)
        self.assertEqual(self.mandate.status, DirectDebitMandate.STATUS_FAILED)
        self.assertTrue(
            Alert.objects.filter(
                tenant=self.tenant, alert_type="direct_debit_mandate_failed"
            ).exists()
        )

    def test_ingelogd_betaald_wordt_geldig_zonder_lege_bevestigmail(self) -> None:
        user = User.objects.create(username="ingelogd-webhook")
        CustomerAccount.objects.create(user=user, customer=self.customer, tenant=self.tenant)
        RecurringCheckoutIntent.objects.filter(source_order=self.order).update(
            requires_activation=False
        )
        DirectDebitMandate.objects.filter(pk=self.mandate.pk).update(
            status=DirectDebitMandate.STATUS_PENDING
        )

        with patch(_CONFIRMED_MAIL) as bevestigmail:
            self._webhook(_mollie("paid", "mdt_klant"))

        self.mandate.refresh_from_db()
        self.assertEqual(self.mandate.status, DirectDebitMandate.STATUS_VALID)
        self.assertEqual(self.mandate.mollie_mandate_id, "mdt_klant")
        bevestigmail.assert_not_called()

    def test_mislukt_zet_machtiging_op_failed_en_mailt_gewoon(self) -> None:
        for status in ("failed", "expired", "canceled"):
            with self.subTest(status=status):
                DirectDebitMandate.objects.filter(pk=self.mandate.pk).update(
                    status=DirectDebitMandate.STATUS_AWAITING_ACTIVATION
                )
                Order.objects.filter(pk=self.order.pk).update(
                    status="pending", payment_failed_at=None
                )
                Payment.objects.filter(pk=self.payment.pk).update(status="pending")

                with (
                    patch(_FAILED_MAIL) as mislukt_mail,
                    self.captureOnCommitCallbacks(execute=True),
                ):
                    self._webhook(_mollie(status, None))

                self.mandate.refresh_from_db()
                self.order.refresh_from_db()
                self.assertEqual(self.mandate.status, DirectDebitMandate.STATUS_FAILED)
                self.assertEqual(self.order.status, "failed")
                self.assertEqual(
                    [c.kwargs["mail_type"] for c in mislukt_mail.call_args_list], ["payment_failed"]
                )

    def test_checkoutorder_is_geen_bevestigroute_order(self) -> None:
        self.assertTrue(is_checkout_first_payment(self.payment))
        self.assertFalse(is_mandate_first_order(self.order))


class ExistingConfirmRouteUnchangedTests(CheckoutFirstPaymentWebhookFixture):
    """De bestaande bevestigroute (zonder checkout-wens) houdt zijn eigen gedrag."""

    def setUp(self) -> None:
        super().setUp()
        RecurringCheckoutIntent.objects.filter(source_order=self.order).delete()
        DirectDebitMandate.objects.filter(pk=self.mandate.pk).update(
            status=DirectDebitMandate.STATUS_PENDING, invite_sent_at=timezone.now()
        )
        self.mandate.refresh_from_db()

    def test_mislukte_eerste_betaling_laat_de_machtiging_wachten(self) -> None:
        self.assertFalse(fail_checkout_first_payment(self.payment))
        self.mandate.refresh_from_db()
        self.assertEqual(self.mandate.status, DirectDebitMandate.STATUS_PENDING)
        self.assertTrue(is_mandate_first_order(self.order))


class _IngelogdBasis(CheckoutFirstPaymentWebhookFixture):
    """Ingelogde klant, checkout met incasso; machtiging wacht op de eerste betaling."""

    def setUp(self) -> None:
        super().setUp()
        user = User.objects.create(username="ingelogd-incasso")
        CustomerAccount.objects.create(user=user, customer=self.customer, tenant=self.tenant)
        RecurringCheckoutIntent.objects.filter(source_order=self.order).update(
            requires_activation=False
        )
        DirectDebitMandate.objects.filter(pk=self.mandate.pk).update(
            status=DirectDebitMandate.STATUS_PENDING
        )
        self.tenant.notification_email = "bakker@example.com"
        self.tenant.save(update_fields=["notification_email"])

    def _loopt_meldingen(self) -> int:
        return Alert.objects.filter(
            tenant=self.tenant, alert_type="recurring_mandate_confirmed"
        ).count()


class IngelogdeIncassoCheckoutTests(_IngelogdBasis):
    """Koude blik 5 okt (keuze b): "loopt" pas als het loopt; afgewezen wens trekt in."""

    def test_webhook_meldt_de_bakker_nog_niet_dat_het_loopt(self) -> None:
        with patch(_CONFIRMED_MAIL):
            self._webhook(_mollie("paid", "mdt_klant"))
        self.mandate.refresh_from_db()
        self.assertEqual(self.mandate.status, DirectDebitMandate.STATUS_VALID)
        self.assertEqual(self._loopt_meldingen(), 0)

    def test_geen_haalbare_dag_wijst_af_en_trekt_de_machtiging_in(self) -> None:
        from recurring_orders.models import INTENT_STATUS_REJECTED

        intent = RecurringCheckoutIntent.objects.get(source_order=self.order)
        assert self.order.pickup_location is not None
        dicht = intent.start_date.isoweekday()
        self.order.pickup_location.open_days = [d for d in range(1, 8) if d != dicht]
        self.order.pickup_location.save(update_fields=["open_days"])
        from recurring_orders.services.checkout_activation import handle_checkout_intent_outcome

        with patch(_CONFIRMED_MAIL):
            self._webhook(_mollie("paid", "mdt_klant"))  # machtiging geldig, wens nog pending
        with (
            patch("payments.services_direct_debit_revoke._delete_at_mollie") as mollie,
            patch("notifications.email_queue.enqueue.enqueue"),
            self.captureOnCommitCallbacks(execute=True),
        ):
            handle_checkout_intent_outcome(self.order.pk, "paid")
        intent.refresh_from_db()
        self.mandate.refresh_from_db()
        self.assertEqual(intent.status, INTENT_STATUS_REJECTED)
        self.assertEqual(self.mandate.status, DirectDebitMandate.STATUS_REVOKED)
        mollie.assert_called_once()
        self.assertEqual(self._loopt_meldingen(), 0)


class IngelogdeIncassoCheckoutGeslaagdTests(_IngelogdBasis):
    def test_lukt_het_dan_meldt_de_checkout_dat_het_loopt(self) -> None:
        from recurring_orders.models import INTENT_STATUS_ACTIVATED

        with patch(_CONFIRMED_MAIL):
            self._webhook(_mollie("paid", "mdt_klant"))
        from recurring_orders.services.checkout_activation import _handle_checkout_intent_outcome

        with (
            patch("notifications.email_queue.enqueue.enqueue"),
            # De incasso-poorten (Mollie-profiel) staan open: daar gaat deze test niet over.
            patch(
                "recurring_orders.services.mandate.direct_debit_refusal_reason", return_value=None
            ),
        ):
            _handle_checkout_intent_outcome(self.order.pk, "paid")
        intent = RecurringCheckoutIntent.objects.get(source_order=self.order)
        self.assertEqual(intent.status, INTENT_STATUS_ACTIVATED)
        self.assertEqual(self._loopt_meldingen(), 1)


class CheckoutMachtigingIntrekkenTests(CheckoutFirstPaymentWebhookFixture):
    def test_niet_intrekken_als_een_andere_incasso_herhaling_erop_leunt(self) -> None:
        from payments.services_direct_debit_revoke import (
            REVOKE_REFUSED,
            revoke_checkout_mandate_zonder_herhaling,
        )
        from recurring_orders.models import OrderSchedule, ScheduleTemplate

        DirectDebitMandate.objects.filter(pk=self.mandate.pk).update(
            status=DirectDebitMandate.STATUS_VALID, mollie_mandate_id="mdt_klant"
        )
        ander = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("5.00"),
            fulfilment_type="pickup",
            pickup_date=timezone.localdate() - timedelta(days=3),
        )
        sjabloon = ScheduleTemplate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            payment_method="direct_debit",
            fulfilment_type="pickup",
            pickup_location=self.order.pickup_location,
        )
        OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=ander,
            template=sjabloon,
            frequency="weekly",
            start_date=timezone.localdate(),
            next_run_date=timezone.localdate() + timedelta(days=3),
            created_by_tenant=True,
        )
        with patch("payments.services_direct_debit_revoke._delete_at_mollie") as mollie:
            uitkomst = revoke_checkout_mandate_zonder_herhaling(self.mandate, reason="test")
        self.assertEqual(uitkomst, REVOKE_REFUSED)
        mollie.assert_not_called()


class IngelogdeIncassoAndereFoutTests(_IngelogdBasis):
    """Koude blik op 3af385536: elke starfout zichtbaar, en geen "loopt" voor een oude machtiging."""

    def test_andere_weigering_wijst_af_met_reden_zonder_intrekken(self) -> None:
        from recurring_orders.models import INTENT_STATUS_REJECTED
        from recurring_orders.services.checkout_activation import _handle_checkout_intent_outcome

        with patch(_CONFIRMED_MAIL):
            self._webhook(_mollie("paid", "mdt_klant"))
        with (
            patch(
                "recurring_orders.services.mandate.direct_debit_refusal_reason",
                return_value="Je Mollie-profiel kan nog geen automatische incasso.",
            ),
            patch("payments.services_direct_debit_revoke._delete_at_mollie") as mollie,
            patch("notifications.email_queue.enqueue.enqueue") as mail,
            self.captureOnCommitCallbacks(execute=True),
        ):
            _handle_checkout_intent_outcome(self.order.pk, "paid")
        intent = RecurringCheckoutIntent.objects.get(source_order=self.order)
        self.mandate.refresh_from_db()
        self.assertEqual(intent.status, INTENT_STATUS_REJECTED)
        self.assertEqual(self.mandate.status, DirectDebitMandate.STATUS_VALID)
        mollie.assert_not_called()
        self.assertIn("Mollie-profiel", mail.call_args.kwargs["context_ids"]["reden"])

    def test_oude_eigen_machtiging_geeft_geen_loopt_melding(self) -> None:
        from recurring_orders.models import INTENT_STATUS_ACTIVATED
        from recurring_orders.services.checkout_activation import _handle_checkout_intent_outcome

        # De klant had al een eigen geldige machtiging; die van deze checkout telt niet.
        DirectDebitMandate.objects.filter(pk=self.mandate.pk).update(
            status=DirectDebitMandate.STATUS_FAILED
        )
        DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=DirectDebitMandate.STATUS_VALID,
            mollie_mandate_id="mdt_oud",
        )
        Payment.objects.filter(pk=self.payment.pk).update(status="paid")
        Order.objects.filter(pk=self.order.pk).update(status="processing")
        with (
            patch("notifications.email_queue.enqueue.enqueue"),
            patch(
                "recurring_orders.services.mandate.direct_debit_refusal_reason", return_value=None
            ),
        ):
            _handle_checkout_intent_outcome(self.order.pk, "paid")
        intent = RecurringCheckoutIntent.objects.get(source_order=self.order)
        self.assertEqual(intent.status, INTENT_STATUS_ACTIVATED)
        self.assertEqual(self._loopt_meldingen(), 0)

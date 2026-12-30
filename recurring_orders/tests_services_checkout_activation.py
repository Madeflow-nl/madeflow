"""Integratietests voor server-side activatie van checkout-herhaalintenties."""

from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.utils import timezone

from accounts.models import CustomerAccount
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import Order, PickupLocation
from payments.models import DirectDebitMandate, Payment, TenantPaymentSettings
from payments.services import PaymentService
from payments.services_btcpay import process_btcpay_invoice
from recurring_orders.models import (
    INTENT_STATUS_ACTIVATED,
    INTENT_STATUS_PENDING,
    INTENT_STATUS_REJECTED,
    OrderSchedule,
    RecurringCheckoutIntent,
)
from recurring_orders.schedule_helpers import first_run_after
from recurring_orders.services.checkout_activation import (
    accepted_without_provider_settle,
    handle_checkout_intent_outcome,
    schedule_checkout_intent_outcome,
)
from recurring_orders.services.checkout_intent import save_checkout_intent
from shop.services.confirmation_recurring import build_confirmation_recurring_context


class CheckoutActivationFixture(TwoTenantTestCase):
    """Betaalde afhaalorder met accountklant en één pending herhaalintentie."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Checkout", address="Teststraat 1"
        )
        CustomerAccount.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            user=self.user,
            allows_on_account=True,
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("9.00"),
            fulfilment_type="pickup",
            pickup_date=timezone.localdate() + timedelta(days=7),
            pickup_location=self.location,
        )
        Payment.objects.create(
            order=self.order,
            status="paid",
            amount=self.order.total,
            paid_at=timezone.now(),
        )
        assert self.order.pickup_date is not None
        self.intent = save_checkout_intent(
            tenant=self.tenant,
            source_order=self.order,
            frequency="biweekly",
            weekday_mask=[],
            interval_days=None,
            start_date=self.order.pickup_date + timedelta(days=7),
            actor_user=self.user,
        )


class CheckoutActivationTests(CheckoutActivationFixture):
    """Alleen een gezaghebbende settle maakt exact één schedule."""

    def test_paid_activeert_schedule_exact_eenmaal(self) -> None:
        handle_checkout_intent_outcome(self.order.pk, "paid")
        self.intent.refresh_from_db()
        first_activated_at = self.intent.activated_at

        handle_checkout_intent_outcome(self.order.pk, "paid")
        self.intent.refresh_from_db()

        self.assertEqual(self.intent.status, INTENT_STATUS_ACTIVATED)
        self.assertEqual(self.intent.activated_at, first_activated_at)
        self.assertEqual(OrderSchedule.objects.filter(template_order=self.order).count(), 1)
        schedule = self.intent.activated_schedule
        assert schedule is not None

    def test_herhaling_uit_een_ideal_checkout_loopt_op_rekening(self) -> None:
        """Besluit 19 nov 2026, 1a.

        Ook als de intentie expliciet ``mollie`` draagt: de afspraak komt op rekening, en
        een dubbele callback botst daar niet op.
        """
        for gekozen in ("", "mollie"):
            with self.subTest(gekozen=gekozen):
                RecurringCheckoutIntent.objects.filter(pk=self.intent.pk).update(
                    status=INTENT_STATUS_PENDING,
                    activated_schedule=None,
                    activated_at=None,
                    payment_method=gekozen,
                )
                OrderSchedule.objects.filter(template_order=self.order).delete()

                handle_checkout_intent_outcome(self.order.pk, "paid")
                handle_checkout_intent_outcome(self.order.pk, "paid")

                schedule = OrderSchedule.objects.get(template_order=self.order)
                assert schedule.template is not None
                self.assertEqual(schedule.template.payment_method, "on_account")

    def test_accepted_without_provider_settle_herkent_alle_directe_paden(self) -> None:
        for payment_method in ("cod", "on_account"):
            with self.subTest(payment_method=payment_method):
                self.order.payment_method = payment_method
                self.assertTrue(accepted_without_provider_settle(self.order))

        self.order.payment_method = "mollie"
        self.assertFalse(accepted_without_provider_settle(self.order))
        self.order.total = Decimal("0.00")
        self.assertTrue(accepted_without_provider_settle(self.order))
        self.order.total = Decimal("9.00")
        self.order.tenant.is_demo = True
        self.assertTrue(accepted_without_provider_settle(self.order))

    @patch("recurring_orders.services.mandate.verify_direct_debit_ready", return_value=True)
    def test_direct_debit_activeert_als_wachtende_mandaatflow(self, _mock_ready: MagicMock) -> None:
        self.tenant.direct_debit_enabled = True
        self.tenant.mollie_api_key = "test_key"
        self.tenant.save(update_fields=["direct_debit_enabled", "mollie_api_key"])
        self.intent.payment_method = "direct_debit"
        self.intent.save(update_fields=["payment_method", "updated_at"])

        handle_checkout_intent_outcome(self.order.pk, "paid")

        self.intent.refresh_from_db()
        schedule = self.intent.activated_schedule
        assert schedule is not None
        self.assertEqual(self.intent.status, INTENT_STATUS_ACTIVATED)
        self.assertFalse(schedule.is_active)
        self.assertTrue(schedule.awaiting_confirmation)
        self.assertTrue(
            DirectDebitMandate.objects.filter(schedule=schedule, status="pending").exists()
        )

    def test_onbetaalde_order_kan_niet_via_losse_servicecall_activeren(self) -> None:
        self.order.payments.update(status="pending", paid_at=None)

        handle_checkout_intent_outcome(self.order.pk, "paid")

        self.intent.refresh_from_db()
        self.assertEqual(self.intent.status, INTENT_STATUS_PENDING)
        self.assertFalse(OrderSchedule.objects.filter(template_order=self.order).exists())

    @patch("recurring_orders.services.create.enqueue")
    def test_provideruitkomst_wacht_op_databasecommit(self, _mock_enqueue: MagicMock) -> None:
        with self.captureOnCommitCallbacks(execute=True):
            schedule_checkout_intent_outcome(self.order.pk, "paid")
            self.intent.refresh_from_db()
            self.assertEqual(self.intent.status, INTENT_STATUS_PENDING)

        self.intent.refresh_from_db()
        self.assertEqual(self.intent.status, INTENT_STATUS_ACTIVATED)

    def test_terminale_betaalfout_wijst_intentie_af(self) -> None:
        for outcome in ("failed", "cancelled", "expired"):
            with self.subTest(outcome=outcome):
                intent = RecurringCheckoutIntent.objects.get(pk=self.intent.pk)
                intent.status = INTENT_STATUS_PENDING
                intent.rejected_at = None
                intent.save(update_fields=["status", "rejected_at", "updated_at"])

                handle_checkout_intent_outcome(self.order.pk, outcome)

                intent.refresh_from_db()
                self.assertEqual(intent.status, INTENT_STATUS_REJECTED)
                self.assertFalse(OrderSchedule.objects.filter(template_order=self.order).exists())

    def test_verkeerde_klantbinding_faalt_dicht(self) -> None:
        RecurringCheckoutIntent.objects.filter(pk=self.intent.pk).update(
            customer=self.other_customer
        )

        handle_checkout_intent_outcome(self.order.pk, "paid")

        self.intent.refresh_from_db()
        self.assertEqual(self.intent.status, INTENT_STATUS_PENDING)
        self.assertFalse(OrderSchedule.objects.filter(template_order=self.order).exists())


class CheckoutPaymentSettleIntegrationTests(CheckoutActivationTests):
    def setUp(self) -> None:
        super().setUp()
        for target in (
            "orders.services._order_confirmation_email.enqueue",
            "orders.services._order_status_email.enqueue",
            "recurring_orders.services.create.enqueue",
        ):
            patcher = patch(target)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _reset_for_webhook(self, *, method: str, external_id: str) -> Payment:
        self.order.payment_method = method
        self.order.status = "pending"
        self.order.save(update_fields=["payment_method", "status", "updated_at"])
        self.order.payments.all().delete()
        values = {
            "order": self.order,
            "status": "pending",
            "amount": self.order.total,
            "method": method,
        }
        if method == "bitcoin":
            values["btcpay_invoice_id"] = external_id
        else:
            values["mollie_payment_id"] = external_id
        return Payment.objects.create(**values)

    @patch("payments.services.MollieClient")
    def test_mollie_paid_activeert_ook_zonder_browserresponse(
        self, mock_client_class: MagicMock
    ) -> None:
        self.tenant.mollie_api_key = "test_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        self._reset_for_webhook(method="mollie", external_id="tr_checkout_intent")
        mollie_payment = MagicMock(
            id="tr_checkout_intent", status="paid", method="ideal", paid_at=timezone.now()
        )
        mock_client_class.return_value.payments.get.return_value = mollie_payment

        with self.captureOnCommitCallbacks(execute=True):
            PaymentService(tenant=self.tenant).process_webhook("tr_checkout_intent")

        self.intent.refresh_from_db()
        self.assertEqual(self.intent.status, INTENT_STATUS_ACTIVATED)
        self.assertEqual(OrderSchedule.objects.filter(template_order=self.order).count(), 1)

    @patch("payments.services.MollieClient")
    def test_mollie_afgebroken_activeert_nooit(self, mock_client_class: MagicMock) -> None:
        self.tenant.mollie_api_key = "test_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        self._reset_for_webhook(method="mollie", external_id="tr_checkout_cancelled")
        mock_client_class.return_value.payments.get.return_value = MagicMock(
            id="tr_checkout_cancelled", status="canceled", method=None, paid_at=None
        )

        with self.captureOnCommitCallbacks(execute=True):
            PaymentService(tenant=self.tenant).process_webhook("tr_checkout_cancelled")

        self.intent.refresh_from_db()
        self.assertEqual(self.intent.status, INTENT_STATUS_REJECTED)
        self.assertFalse(OrderSchedule.objects.filter(template_order=self.order).exists())

    @patch(
        "recurring_orders.services.checkout_activation.create_schedule",
        side_effect=RuntimeError("schedule stuk"),
    )
    @patch("payments.services.MollieClient")
    def test_mollie_activatiefout_behoudt_betaalfeit(
        self, mock_client_class: MagicMock, _mock_create: MagicMock
    ) -> None:
        self.tenant.mollie_api_key = "test_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        payment = self._reset_for_webhook(method="mollie", external_id="tr_activation_error")
        mock_client_class.return_value.payments.get.return_value = MagicMock(
            id="tr_activation_error", status="paid", method="ideal", paid_at=timezone.now()
        )

        with self.captureOnCommitCallbacks(execute=True):
            PaymentService(tenant=self.tenant).process_webhook("tr_activation_error")

        payment.refresh_from_db()
        self.intent.refresh_from_db()
        self.assertEqual(payment.status, "paid")
        self.assertEqual(self.intent.status, INTENT_STATUS_PENDING)
        self.assertFalse(OrderSchedule.objects.filter(template_order=self.order).exists())

    @patch("payments.services_btcpay.BtcpayService.get_invoice")
    def test_btcpay_dubbele_callback_activeert_eenmaal(self, mock_get: MagicMock) -> None:
        settings_obj, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        settings_obj.btcpay_server_url = "https://btcpay.example.nl"
        settings_obj.btcpay_store_id = "store123"
        settings_obj.btcpay_api_key = "token_abc"
        settings_obj.btcpay_webhook_secret = "whsec_xyz"
        settings_obj.save()
        self._reset_for_webhook(method="bitcoin", external_id="BTC-INTENT-1")
        mock_get.return_value = {"status": "Settled"}

        with self.captureOnCommitCallbacks(execute=True):
            process_btcpay_invoice("BTC-INTENT-1")
        with self.captureOnCommitCallbacks(execute=True):
            process_btcpay_invoice("BTC-INTENT-1")

        self.intent.refresh_from_db()
        self.assertEqual(self.intent.status, INTENT_STATUS_ACTIVATED)
        self.assertEqual(OrderSchedule.objects.filter(template_order=self.order).count(), 1)


class CheckoutActivationShiftedStartTests(FrozenTimeMixin, CheckoutActivationFixture):
    """Late settle: een verstreken startdatum schuift door in plaats van stil te sterven."""

    def _verstreken(self) -> None:
        """Zet de gekozen startdatum op gisteren (en de afhaaldatum daarvóór)."""
        gisteren = timezone.localdate() - timedelta(days=1)
        Order.objects.filter(pk=self.order.pk).update(pickup_date=gisteren - timedelta(days=7))
        RecurringCheckoutIntent.objects.filter(pk=self.intent.pk).update(start_date=gisteren)
        self.intent.refresh_from_db()
        self.order.refresh_from_db()

    def _verwacht(self) -> object:
        return first_run_after(
            frequency=self.intent.frequency,
            weekday_mask=list(self.intent.weekday_mask),
            interval_days=self.intent.interval_days,
            from_date=self.intent.start_date,
            until_date=timezone.localdate(),
        )

    def test_verstreken_startdatum_schuift_door_en_activeert(self) -> None:
        self._verstreken()
        gekozen = self.intent.start_date

        with self.assertNoLogs("recurring_orders.services.checkout_activation", level="ERROR"):
            handle_checkout_intent_outcome(self.order.pk, "paid")

        self.intent.refresh_from_db()
        schedule = self.intent.activated_schedule
        assert schedule is not None
        self.assertEqual(self.intent.status, INTENT_STATUS_ACTIVATED)
        self.assertEqual(schedule.start_date, self._verwacht())
        self.assertGreater(schedule.start_date, timezone.localdate())
        self.assertEqual(schedule.next_run_date, schedule.start_date)
        self.assertEqual(self.intent.start_date, gekozen)
        self.assertTrue(schedule.is_active)

        context = build_confirmation_recurring_context(
            tenant=self.tenant,
            order=self.order,
            account=CustomerAccount.objects.get(user=self.user),
            create_account_url="",
        )
        self.assertTrue(context["confirmation_recurring_show"])
        self.assertFalse(context["confirmation_recurring_pending"])

    @patch("recurring_orders.services.mandate.verify_direct_debit_ready", return_value=True)
    def test_verstreken_startdatum_schuift_ook_door_bij_incasso(self, _ready: MagicMock) -> None:
        self.tenant.direct_debit_enabled = True
        self.tenant.mollie_api_key = "test_key"
        self.tenant.save(update_fields=["direct_debit_enabled", "mollie_api_key"])
        self.intent.payment_method = "direct_debit"
        self.intent.save(update_fields=["payment_method", "updated_at"])
        self._verstreken()

        handle_checkout_intent_outcome(self.order.pk, "paid")

        self.intent.refresh_from_db()
        schedule = self.intent.activated_schedule
        assert schedule is not None
        self.assertEqual(self.intent.status, INTENT_STATUS_ACTIVATED)
        self.assertEqual(schedule.start_date, self._verwacht())
        self.assertTrue(schedule.awaiting_confirmation)
        self.assertTrue(
            DirectDebitMandate.objects.filter(schedule=schedule, status="pending").exists()
        )

    def test_toekomstige_startdatum_blijft_ongewijzigd(self) -> None:
        gekozen = self.intent.start_date
        self.assertGreater(gekozen, timezone.localdate())

        handle_checkout_intent_outcome(self.order.pk, "paid")

        self.intent.refresh_from_db()
        schedule = self.intent.activated_schedule
        assert schedule is not None
        self.assertEqual(schedule.start_date, gekozen)


class GeenHaalbareStartTests(CheckoutActivationFixture):
    """Keuze 5 okt (1a): geen enkele dag kan meer, dan afwijzen en de bakker mailen."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.notification_email = "bakker@example.com"
        self.tenant.save(update_fields=["notification_email"])
        assert self.order.pickup_date is not None
        # Na de checkout gaat het afhaalpunt op de weekdag van het ritme dicht (om de week
        # blijft op die weekdag): er is dus geen dag meer die kan.
        dicht = (self.order.pickup_date + timedelta(days=7)).isoweekday()
        self.location.open_days = [d for d in range(1, 8) if d != dicht]
        self.location.save(update_fields=["open_days"])

    def test_wens_afgewezen_bakker_gemaild_bestelling_blijft(self) -> None:
        from unittest.mock import patch

        from recurring_orders.models import INTENT_STATUS_REJECTED

        with (
            patch("notifications.email_queue.enqueue.enqueue") as mail,
            self.captureOnCommitCallbacks(execute=True),
        ):
            handle_checkout_intent_outcome(self.order.pk, "paid")
        self.intent.refresh_from_db()
        self.order.refresh_from_db()
        self.assertEqual(self.intent.status, INTENT_STATUS_REJECTED)
        self.assertFalse(OrderSchedule.objects.filter(template_order=self.order).exists())
        self.assertEqual(self.order.status, "processing")
        mail.assert_called_once()
        self.assertEqual(mail.call_args.kwargs["mail_type"], "recurring_start_mislukt_bakker")
        self.assertEqual(mail.call_args.kwargs["recipient"], "bakker@example.com")
        self.assertEqual(
            mail.call_args.kwargs["idempotency_key"], f"start-mislukt-bakker:{self.intent.pk}"
        )

    def test_de_mail_noemt_klant_bestelling_en_reden(self) -> None:
        from notifications.email_queue._renderers_recurring import (
            render_recurring_start_mislukt_bakker,
        )

        onderwerp, html, _tekst, _van = render_recurring_start_mislukt_bakker(
            self.tenant.id, {"intent_id": self.intent.pk}
        )
        self.assertIn("Vaste bestelling kon niet starten", onderwerp)
        self.assertIn(self.order.order_number or "", html)
        self.assertIn("dicht", html)
        self.assertNotIn("Kies een dag", html)
        self.assertIn("een andere dag of een ander product", html)

    def test_andere_reden_krijgt_eigen_advies_en_alleen_de_eerste_zin(self) -> None:
        from notifications.email_queue._renderers_recurring import (
            render_recurring_start_mislukt_bakker,
        )

        _o, html, _t, _v = render_recurring_start_mislukt_bakker(
            self.tenant.id,
            {
                "intent_id": self.intent.pk,
                "reden": "Je Mollie-profiel kan nog geen automatische incasso. Kies iDEAL.",
            },
        )
        self.assertIn("Je Mollie-profiel kan nog geen automatische incasso.", html)
        self.assertNotIn("Kies iDEAL", html)
        self.assertIn("Mollie-instellingen", html)
        self.assertNotIn("een andere dag of een ander product", html)

    def test_andere_tenant_kan_de_mail_niet_renderen(self) -> None:
        from notifications.email_queue._renderers_recurring import (
            render_recurring_start_mislukt_bakker,
        )
        from notifications.exceptions import MailgunPermanent

        with self.assertRaises(MailgunPermanent):
            render_recurring_start_mislukt_bakker(
                self.other_tenant.id, {"intent_id": self.intent.pk}
            )

    def test_klant_leest_dat_hij_betaald_heeft_en_de_bakkerij_belt(self) -> None:
        """Koude blik op f30a60905: niet "de betaling is niet afgerond" na een afwijzing ná betaling."""
        from unittest.mock import patch

        with patch("notifications.email_queue.enqueue.enqueue"):
            handle_checkout_intent_outcome(self.order.pk, "paid")
        context = build_confirmation_recurring_context(
            tenant=self.tenant,
            order=self.order,
            account=CustomerAccount.objects.get(user=self.user),
            create_account_url="",
        )
        self.assertTrue(context["confirmation_recurring_niet_gestart"])
        self.assertFalse(context["confirmation_recurring_rejected"])

"""Activatie van een gast na de klik (PLAN_VASTE_BESTELLING_ALS_GAST COMMIT_12a).

Auth-ingang en geldpad. Activeren kan alleen voor het account van
precies de klant van de intentie; een eigen geldige machtiging van de klant wint en
de nieuwe wordt ingetrokken. Zie ``docs/features/vaste-bestelling-als-gast.md``.
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.utils import timezone

from accounts.models import CustomerAccount
from core.models import ActivityLog
from customers.models import Customer
from payments.models import DirectDebitMandate
from recurring_orders.models import (
    INTENT_STATUS_ACTIVATED,
    INTENT_STATUS_AWAITING_ACTIVATION,
    RecurringCheckoutIntent,
)
from recurring_orders.services.checkout_activation import handle_checkout_intent_outcome
from recurring_orders.services.guest_activation import (
    RESULT_ACTIVATED,
    RESULT_ALREADY,
    RESULT_EXPIRED,
    RESULT_NOT_ALLOWED,
    RESULT_ON_EXISTING_MANDATE,
    RESULT_UNAVAILABLE,
    ROUTE_ADDRESS_ELSEWHERE,
    ROUTE_EXISTING_ACCOUNT,
    ROUTE_NEW_ACCOUNT,
    activate_guest_recurring,
    activate_new_guest,
    activation_route,
    create_guest_account,
    refuse_address_elsewhere,
)
from recurring_orders.tests_services_checkout_guest_activation import GuestActivationFixture

_PAYMENT_SERVICE = "payments.services.PaymentService"


class WaitingGuestFixture(GuestActivationFixture):
    """Betaalde gastwens die wacht op de klik, met een gast-machtiging mét Mollie-id."""

    def setUp(self) -> None:
        super().setUp()
        self.customer.mollie_customer_id = "cst_gast"
        self.customer.email = "gast@example.com"
        self.customer.save(update_fields=["mollie_customer_id", "email"])
        handle_checkout_intent_outcome(self.order.pk, "paid")
        self.intent.refresh_from_db()
        assert self.intent.status == INTENT_STATUS_AWAITING_ACTIVATION

    def _account(self) -> CustomerAccount:
        return create_guest_account(
            self.intent, first_name="Sanne", last_name="de Boer", password="Brood-Bakken-2026!"
        )


class GuestAccountTests(WaitingGuestFixture):
    """Account op het bestaande klantrecord, zonder iets te overschrijven."""

    def test_account_zonder_rekeningrecht_en_klantrecord_onaangeroerd(self) -> None:
        naam_voor = self.customer.name

        account = self._account()

        self.customer.refresh_from_db()
        self.assertFalse(account.allows_on_account)
        self.assertEqual(account.customer_id, self.customer.pk)
        self.assertEqual(account.user.username, "gast@example.com")
        self.assertEqual((account.user.first_name, account.user.last_name), ("Sanne", "de Boer"))
        self.assertTrue(account.user.check_password("Brood-Bakken-2026!"))
        self.assertEqual(self.customer.name, naam_voor)

    def test_bezet_adres_geeft_een_fout(self) -> None:
        User.objects.create_user(username="gast@example.com", password="x")

        with self.assertRaises(ValueError):
            self._account()


class ActivateGuestRecurringTests(WaitingGuestFixture):
    """De klik zet alles aan, of zegt precies waarom niet."""

    def test_activeert_machtiging_herhaling_en_intentie(self) -> None:
        account = self._account()

        uitkomst = activate_guest_recurring(self.intent, account)

        self.intent.refresh_from_db()
        self.mandate.refresh_from_db()
        account.refresh_from_db()
        schedule = self.intent.activated_schedule
        assert schedule is not None
        self.assertEqual(uitkomst, RESULT_ACTIVATED)
        self.assertEqual(self.intent.status, INTENT_STATUS_ACTIVATED)
        self.assertEqual(self.mandate.status, DirectDebitMandate.STATUS_VALID)
        self.assertEqual(self.mandate.schedule_id, schedule.pk)
        self.assertIsNotNone(self.mandate.confirmed_at)
        self.assertTrue(schedule.is_active)
        self.assertFalse(account.allows_on_account)
        self.assertEqual(account.invoice_frequency, "monthly")
        self.assertTrue(account.auto_send_invoice)
        self.assertTrue(
            ActivityLog.objects.filter(
                action="recurring_guest_activated", target_id=self.intent.pk
            ).exists()
        )

    def test_verstreken_startdatum_schuift_door_bij_de_klik(self) -> None:
        schedule = self.intent.activated_schedule
        assert schedule is not None
        vandaag = timezone.localdate()
        type(schedule).objects.filter(pk=schedule.pk).update(
            start_date=vandaag - timedelta(days=2), next_run_date=vandaag - timedelta(days=2)
        )

        activate_guest_recurring(self.intent, self._account())

        schedule.refresh_from_db()
        self.assertGreater(schedule.next_run_date, vandaag)
        self.assertEqual(schedule.start_date, schedule.next_run_date)

    def test_doorgeschoven_start_landt_op_een_dag_die_kan(self) -> None:
        """Koude blik 5 okt: bij de klik ook de eerste haalbare ritmedag, niet een dichte dag."""
        schedule = self.intent.activated_schedule
        assert schedule is not None
        vandaag = timezone.localdate()
        type(self.intent).objects.filter(pk=self.intent.pk).update(
            frequency="custom_interval", interval_days=1
        )
        self.intent.refresh_from_db()
        type(schedule).objects.filter(pk=schedule.pk).update(
            start_date=vandaag - timedelta(days=2), next_run_date=vandaag - timedelta(days=2)
        )
        dicht = self.intent.start_date
        locatie = self.intent.source_order.pickup_location
        assert locatie is not None
        locatie.open_days = [d for d in range(1, 8) if d != dicht.isoweekday()]
        locatie.save(update_fields=["open_days"])

        activate_guest_recurring(self.intent, self._account())

        schedule.refresh_from_db()
        self.assertEqual(schedule.next_run_date, dicht + timedelta(days=1))

    def test_eigen_geldige_machtiging_wint_en_de_nieuwe_wordt_ingetrokken(self) -> None:
        eigen = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=DirectDebitMandate.STATUS_VALID,
            mollie_mandate_id="mdt_eigen",
        )
        with patch(_PAYMENT_SERVICE) as service_cls:
            mollie_customer = MagicMock()
            service_cls.return_value.client.customers.get.return_value = mollie_customer
            uitkomst = activate_guest_recurring(self.intent, self._account())

        self.mandate.refresh_from_db()
        eigen.refresh_from_db()
        self.intent.refresh_from_db()
        self.assertEqual(uitkomst, RESULT_ON_EXISTING_MANDATE)
        mollie_customer.mandates.delete.assert_called_once_with("mdt_gast")
        self.assertEqual(self.mandate.status, DirectDebitMandate.STATUS_REVOKED)
        self.assertEqual(eigen.status, DirectDebitMandate.STATUS_VALID)
        self.assertEqual(self.intent.status, INTENT_STATUS_ACTIVATED)

    def test_account_van_een_andere_klant_mag_niet(self) -> None:
        """Misbruik: ingelogd als iemand anders activeert nooit andermans wens."""
        ander = Customer.objects.create(tenant=self.tenant, name="Ander", email="ander@x.nl")
        user = User.objects.create_user(username="ander@x.nl", password="x")
        vreemd = CustomerAccount.objects.create(user=user, customer=ander, tenant=self.tenant)

        uitkomst = activate_guest_recurring(self.intent, vreemd)

        self.intent.refresh_from_db()
        self.mandate.refresh_from_db()
        self.assertEqual(uitkomst, RESULT_NOT_ALLOWED)
        self.assertEqual(self.intent.status, INTENT_STATUS_AWAITING_ACTIVATION)
        self.assertEqual(self.mandate.status, DirectDebitMandate.STATUS_AWAITING_ACTIVATION)

    def test_na_de_termijn_verlopen(self) -> None:
        RecurringCheckoutIntent.objects.filter(pk=self.intent.pk).update(
            activation_expires_at=timezone.now() - timedelta(minutes=1)
        )

        self.assertEqual(activate_guest_recurring(self.intent, self._account()), RESULT_EXPIRED)

    def test_tweede_keer_staat_al_aan(self) -> None:
        account = self._account()
        activate_guest_recurring(self.intent, account)

        self.assertEqual(activate_guest_recurring(self.intent, account), RESULT_ALREADY)

    def test_zonder_mollie_mandaat_id_niet_beschikbaar(self) -> None:
        DirectDebitMandate.objects.filter(pk=self.mandate.pk).update(mollie_mandate_id="")

        uitkomst = activate_guest_recurring(self.intent, self._account())

        self.intent.refresh_from_db()
        self.assertEqual(uitkomst, RESULT_UNAVAILABLE)
        self.assertEqual(self.intent.status, INTENT_STATUS_AWAITING_ACTIVATION)


class ActivateNewGuestTests(WaitingGuestFixture):
    """Account plus activatie: alles of niets."""

    def test_maakt_account_en_zet_aan(self) -> None:
        uitkomst, account = activate_new_guest(
            self.intent, first_name="Sanne", last_name="", password="Brood-Bakken-2026!"
        )

        self.intent.refresh_from_db()
        self.assertEqual(uitkomst, RESULT_ACTIVATED)
        assert account is not None
        self.assertEqual(account.customer_id, self.customer.pk)
        self.assertEqual(self.intent.status, INTENT_STATUS_ACTIVATED)

    def test_mislukte_activatie_laat_geen_account_achter(self) -> None:
        RecurringCheckoutIntent.objects.filter(pk=self.intent.pk).update(
            activation_expires_at=timezone.now() - timedelta(minutes=1)
        )

        uitkomst, account = activate_new_guest(
            self.intent, first_name="Sanne", last_name="", password="Brood-Bakken-2026!"
        )

        self.assertEqual(uitkomst, RESULT_EXPIRED)
        self.assertIsNone(account)
        self.assertFalse(CustomerAccount.objects.filter(customer=self.customer).exists())
        self.assertFalse(User.objects.filter(username="gast@example.com").exists())

    def test_bezet_adres_geeft_niet_beschikbaar(self) -> None:
        User.objects.create_user(username="gast@example.com", password="x")

        uitkomst, account = activate_new_guest(
            self.intent, first_name="Sanne", last_name="", password="Brood-Bakken-2026!"
        )

        self.assertEqual((uitkomst, account), (RESULT_UNAVAILABLE, None))


class ActivationRouteTests(WaitingGuestFixture):
    """Nieuw account, eerst inloggen, of kan niet (COMMIT_13)."""

    def test_zonder_account_en_vrij_adres_nieuw_account(self) -> None:
        self.assertEqual(activation_route(self.intent), ROUTE_NEW_ACCOUNT)

    def test_account_op_dit_klantrecord_eerst_inloggen(self) -> None:
        self._account()

        self.assertEqual(activation_route(self.intent), ROUTE_EXISTING_ACCOUNT)

    def test_adres_is_gebruiker_elders(self) -> None:
        User.objects.create_user(username="GAST@example.com", password="x")

        self.assertEqual(activation_route(self.intent), ROUTE_ADDRESS_ELSEWHERE)

    def test_adres_elders_trekt_in_en_laat_vervallen(self) -> None:
        User.objects.create_user(username="gast@example.com", password="x")
        with patch(_PAYMENT_SERVICE) as service_cls:
            mollie_customer = MagicMock()
            service_cls.return_value.client.customers.get.return_value = mollie_customer
            uitkomst = refuse_address_elsewhere(self.intent)

        self.intent.refresh_from_db()
        self.mandate.refresh_from_db()
        self.assertEqual(uitkomst, "revoked")
        mollie_customer.mandates.delete.assert_called_once_with("mdt_gast")
        self.assertEqual(self.intent.status, "expired")
        self.assertEqual(self.mandate.status, DirectDebitMandate.STATUS_REVOKED)

    def test_weigert_als_het_adres_gewoon_vrij_is(self) -> None:
        """Misbruik: nooit intrekken als activeren wel kan."""
        with patch(_PAYMENT_SERVICE) as service_cls:
            uitkomst = refuse_address_elsewhere(self.intent)

        self.intent.refresh_from_db()
        self.assertEqual(uitkomst, "refused")
        service_cls.assert_not_called()
        self.assertEqual(self.intent.status, INTENT_STATUS_AWAITING_ACTIVATION)


class GuestActivationInvoiceDateTests(WaitingGuestFixture):
    """Regressie koude blik 13 sep 2026: zonder factuurdatum geen factuur en geen incasso."""

    def test_activatie_zet_een_factuurdatum_die_generate_invoices_oppakt(self) -> None:
        from datetime import date

        account = self._account()

        activate_guest_recurring(self.intent, account)

        account.refresh_from_db()
        self.assertEqual(account.invoice_frequency, "monthly")
        self.assertIsNotNone(account.next_invoice_date)
        assert account.next_invoice_date is not None
        self.assertGreaterEqual(account.next_invoice_date, date.today())

    def test_bestaande_factuurdatum_blijft_staan(self) -> None:
        from datetime import date, timedelta

        account = self._account()
        gekozen = date.today() + timedelta(days=20)
        CustomerAccount.objects.filter(pk=account.pk).update(
            invoice_frequency="monthly", next_invoice_date=gekozen
        )
        account.refresh_from_db()

        activate_guest_recurring(self.intent, account)

        account.refresh_from_db()
        self.assertEqual(account.next_invoice_date, gekozen)

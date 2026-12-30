"""Aanvraag van een incasso-machtiging, service-laag (PLAN_HERHALING_INCASSO COMMIT_3).

De bakker kiest incasso; dan zet ``request_mandate`` de vaste bestelling in de
wacht en komt er een mandaat op `pending`. Elke weigering is fail-closed en laat
niets half achter.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.utils import timezone

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase
from orders.models import Order, PickupLocation
from payments.models import DirectDebitMandate
from recurring_orders.models import OrderSchedule
from recurring_orders.services.create import ScheduleValidationError, stop_schedule
from recurring_orders.services.mandate import (
    REASON_EMAIL_IN_USE,
    REASON_GATE_OFF,
    REASON_NO_EMAIL,
    REASON_NO_MOLLIE_KEY,
    REASON_PROFILE_NOT_READY,
    account_possible_for,
    direct_debit_refusal_reason,
    direct_debit_tenant_refusal_reason,
    request_mandate,
)

_CLIENT = "payments.services_direct_debit.MollieClient"
_TEST_KEY = "test_aBcD1234567890aBcD1234567890xy"


def _mollie_methods(*codes: str) -> list[MagicMock]:
    """Een Mollie-methodenlijst met precies deze codes."""
    return [MagicMock(id=code) for code in codes]


class AccountPossibleForTests(MadeFlowTestCase):
    """Een klant kan alleen machtigen als er een account is of kan komen."""

    def test_klant_zonder_email_kan_geen_account(self) -> None:
        self.customer.email = ""
        self.customer.save(update_fields=["email"])
        possible, reason = account_possible_for(self.customer, self.tenant)
        self.assertFalse(possible)
        self.assertEqual(reason, REASON_NO_EMAIL)

    def test_email_al_in_gebruik_als_username(self) -> None:
        """Gebruikersnamen zijn platform-breed uniek; dan kan er geen account bij."""
        self.customer.email = "dubbel@example.com"
        self.customer.save(update_fields=["email"])
        User.objects.create_user(username="dubbel@example.com", password="x")
        possible, reason = account_possible_for(self.customer, self.tenant)
        self.assertFalse(possible)
        self.assertEqual(reason, REASON_EMAIL_IN_USE)

    def test_bestaand_account_mag(self) -> None:
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["email"])
        CustomerAccount.objects.create(user=self.user, customer=self.customer, tenant=self.tenant)
        possible, reason = account_possible_for(self.customer, self.tenant)
        self.assertTrue(possible)
        self.assertEqual(reason, "")

    def test_nieuw_emailadres_mag(self) -> None:
        self.customer.email = "nieuw@example.com"
        self.customer.save(update_fields=["email"])
        possible, _reason = account_possible_for(self.customer, self.tenant)
        self.assertTrue(possible)


class RequestMandateTests(MadeFlowTestCase):
    """De service zet de herhaling in de wacht en weigert fail-closed."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.tenant.direct_debit_enabled = True
        self.tenant.mollie_api_key = _TEST_KEY
        self.tenant.save(update_fields=["direct_debit_enabled", "mollie_api_key"])
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["email"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Bakkerij",
            address="Teststraat 1, 1234 AB Teststad",
        )
        self.template_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 6, 1),
            pickup_location=self.location,
        )
        self.morgen = timezone.localdate() + timedelta(days=1)

    def _request(self) -> tuple[OrderSchedule, DirectDebitMandate]:
        return request_mandate(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.template_order,
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=self.morgen,
            actor=self.user,
        )

    def _profiel_klaar(self) -> Any:  # noqa: ANN401 - contextmanager van patch
        patcher = patch(_CLIENT)
        mock_client = patcher.start()
        client = MagicMock()
        client.methods.list.return_value = _mollie_methods("ideal", "directdebit")
        mock_client.return_value = client
        self.addCleanup(patcher.stop)
        return client

    def test_herhaling_wacht_en_mandaat_staat_pending(self) -> None:
        self._profiel_klaar()
        schedule, mandate = self._request()

        schedule.refresh_from_db()
        self.assertFalse(schedule.is_active)
        self.assertEqual(mandate.status, DirectDebitMandate.STATUS_PENDING)
        self.assertEqual(mandate.schedule_id, schedule.id)
        self.assertIsNotNone(mandate.invite_sent_at)
        assert schedule.template is not None
        schedule.template.refresh_from_db()
        self.assertEqual(schedule.template.payment_method, "direct_debit")

    def test_aanvraag_staat_op_wachten_en_niet_op_gestopt(self) -> None:
        """Het onderscheid waar deze feature om draait: wachtend is niet gestopt."""
        self._profiel_klaar()
        schedule, _mandate = self._request()

        schedule.refresh_from_db()
        self.assertFalse(schedule.is_active)
        self.assertTrue(schedule.awaiting_confirmation)

    def test_met_een_geldige_machtiging_loopt_hij_meteen_en_wacht_niet(self) -> None:
        """Is er al een machtiging, dan valt er niets te bevestigen.

        Zonder het wissen van awaiting_confirmation zou de herhaling tegelijk
        lopen en wachten, en dat weigert de CheckConstraint.
        """
        DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=DirectDebitMandate.STATUS_VALID,
            mollie_mandate_id="mdt_abc",
        )
        self._profiel_klaar()

        schedule, _mandate = self._request()

        schedule.refresh_from_db()
        self.assertTrue(schedule.is_active)
        self.assertFalse(schedule.awaiting_confirmation)

    def test_stoppen_van_een_wachtende_aanvraag_trekt_hem_in(self) -> None:
        self._profiel_klaar()
        schedule, mandate = self._request()

        stop_schedule(schedule, actor_user=self.user)

        schedule.refresh_from_db()
        mandate.refresh_from_db()
        self.assertFalse(schedule.is_active)
        self.assertFalse(schedule.awaiting_confirmation)
        self.assertEqual(mandate.status, DirectDebitMandate.STATUS_REVOKED)

    def test_stoppen_van_een_lopende_incasso_laat_de_machtiging_staan(self) -> None:
        """Daar kunnen nog openstaande facturen aan hangen."""
        mandate = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=DirectDebitMandate.STATUS_VALID,
            mollie_mandate_id="mdt_abc",
        )
        self._profiel_klaar()
        schedule, _ = self._request()
        schedule.refresh_from_db()
        self.assertTrue(schedule.is_active)

        stop_schedule(schedule, actor_user=self.user)

        mandate.refresh_from_db()
        self.assertEqual(mandate.status, DirectDebitMandate.STATUS_VALID)

    def test_activity_log_in_dezelfde_actie(self) -> None:
        """log_mandate_activity schrijft de aanvraag in de audit trail."""
        from core.models.activity import ActivityLog

        self._profiel_klaar()
        _schedule, mandate = self._request()
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant,
                action="recurring_mandate_requested",
                target_id=mandate.pk,
            ).exists()
        )

    def test_cron_ziet_de_wachtende_herhaling_niet(self) -> None:
        """De cron filtert op is_active=True; daarom is de wacht-stand veilig."""
        self._profiel_klaar()
        schedule, _mandate = self._request()
        actieve = OrderSchedule.objects.for_tenant(self.tenant).filter(is_active=True)
        self.assertNotIn(schedule, list(actieve))

    def test_poort_dicht_weigert_zonder_sporen(self) -> None:
        self.tenant.direct_debit_enabled = False
        self.tenant.save(update_fields=["direct_debit_enabled"])
        with self.assertRaises(ScheduleValidationError) as ctx:
            self._request()
        self.assertEqual(str(ctx.exception), REASON_GATE_OFF)
        self.assertEqual(DirectDebitMandate.objects.count(), 0)
        self.assertEqual(OrderSchedule.objects.count(), 0)

    def test_zonder_mollie_key_weigert(self) -> None:
        self.tenant.mollie_api_key = ""
        self.tenant.save(update_fields=["mollie_api_key"])
        with self.assertRaises(ScheduleValidationError) as ctx:
            self._request()
        self.assertEqual(str(ctx.exception), REASON_NO_MOLLIE_KEY)

    def test_profiel_niet_klaar_weigert(self) -> None:
        with patch(_CLIENT) as mock_client:
            client = MagicMock()
            client.methods.list.return_value = _mollie_methods("ideal")
            mock_client.return_value = client
            with self.assertRaises(ScheduleValidationError) as ctx:
                self._request()
        self.assertEqual(str(ctx.exception), REASON_PROFILE_NOT_READY)

    def test_klant_zonder_email_weigert(self) -> None:
        self._profiel_klaar()
        self.customer.email = ""
        self.customer.save(update_fields=["email"])
        with self.assertRaises(ScheduleValidationError) as ctx:
            self._request()
        self.assertEqual(str(ctx.exception), REASON_NO_EMAIL)

    def test_refusal_reason_is_none_als_alles_open_staat(self) -> None:
        self._profiel_klaar()
        self.assertIsNone(direct_debit_refusal_reason(self.tenant, self.customer))


class DirectDebitTenantRefusalReasonTests(MadeFlowTestCase):
    """De bakkerijpoort zonder klant (PLAN_VASTE_BESTELLING_ALS_GAST COMMIT_06)."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.tenant.direct_debit_enabled = True
        self.tenant.mollie_api_key = _TEST_KEY
        self.tenant.save(update_fields=["direct_debit_enabled", "mollie_api_key"])

    def _profiel(self, *codes: str) -> Any:
        patcher = patch(_CLIENT)
        mock_client = patcher.start()
        self.addCleanup(patcher.stop)
        client = MagicMock()
        client.methods.list.return_value = _mollie_methods(*codes)
        mock_client.return_value = client
        return mock_client

    def test_poort_uit(self) -> None:
        self.tenant.direct_debit_enabled = False
        self.assertEqual(direct_debit_tenant_refusal_reason(self.tenant), REASON_GATE_OFF)

    def test_zonder_mollie_key(self) -> None:
        self.tenant.mollie_api_key = ""
        self.assertEqual(direct_debit_tenant_refusal_reason(self.tenant), REASON_NO_MOLLIE_KEY)

    def test_profiel_niet_klaar(self) -> None:
        self._profiel("ideal")
        self.assertEqual(direct_debit_tenant_refusal_reason(self.tenant), REASON_PROFILE_NOT_READY)

    def test_alles_open_zonder_databasevraag(self) -> None:
        self._profiel("ideal", "directdebit")
        direct_debit_tenant_refusal_reason(self.tenant)  # vult de profielcache

        with self.assertNumQueries(0):
            self.assertIsNone(direct_debit_tenant_refusal_reason(self.tenant))

    def test_klantpoort_blijft_in_de_klantvraag(self) -> None:
        """De bakkerijpoort open zegt niets over de klant: die vraag blijft apart."""
        self._profiel("ideal", "directdebit")
        self.customer.email = ""
        self.customer.save(update_fields=["email"])

        self.assertIsNone(direct_debit_tenant_refusal_reason(self.tenant))
        self.assertEqual(direct_debit_refusal_reason(self.tenant, self.customer), REASON_NO_EMAIL)

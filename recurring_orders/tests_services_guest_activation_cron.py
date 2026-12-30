"""Cron voor een vaste bestelling als gast (PLAN_VASTE_BESTELLING_ALS_GAST COMMIT_15).

Geldpad. 47 uur: niets. 48 uur: één herinnering met een verse link. 72 uur: machtiging
in en wens vervallen, met de niet-gestart-mail. Mollie plat: blijft staan voor de
volgende run. Zie ``docs/features/vaste-bestelling-als-gast.md``.
"""

from __future__ import annotations

from datetime import timedelta
from io import StringIO
from typing import Any
from unittest.mock import MagicMock, patch

from django.core.management import call_command
from django.utils import timezone
from mollie.api.error import RequestError

from payments.models import DirectDebitMandate
from recurring_orders.models import (
    INTENT_STATUS_ACTIVATED,
    INTENT_STATUS_AWAITING_ACTIVATION,
    INTENT_STATUS_EXPIRED,
    RecurringCheckoutIntent,
)
from recurring_orders.services.guest_activation_cron import (
    close_stuck_pending_guest_intents,
    process_guest_activations,
    sweep_orphan_activation_mandates,
)
from recurring_orders.services.guest_activation_token import (
    LINK_OPEN,
    load_activation_link,
    make_activation_token,
)
from recurring_orders.tests_services_guest_activation import WaitingGuestFixture

_ENQUEUE = "recurring_orders.services.guest_activation_mail.enqueue"
_PAYMENT_SERVICE = "payments.services.PaymentService"


class GuestActivationCronFixture(WaitingGuestFixture):
    """Wachtende gastwens met gemockte mailqueue en Mollie; zonder eigen tests."""

    def setUp(self) -> None:
        super().setUp()
        enqueue = patch(_ENQUEUE)
        self.enqueue = enqueue.start()
        self.addCleanup(enqueue.stop)
        service = patch(_PAYMENT_SERVICE)
        service_cls = service.start()
        self.addCleanup(service.stop)
        self.mollie_customer = MagicMock()
        service_cls.return_value.client.customers.get.return_value = self.mollie_customer

    def _uren_na_betalen(self, uren: int) -> None:
        """Zet de termijn zo dat 'nu' precies zoveel uur na betalen is."""
        RecurringCheckoutIntent.objects.filter(pk=self.intent.pk).update(
            activation_expires_at=timezone.now() + timedelta(hours=72 - uren)
        )

    def _run(self, *, dry_run: bool = False) -> Any:
        with self.captureOnCommitCallbacks(execute=True):
            return process_guest_activations(self.tenant, timezone.now(), dry_run=dry_run)

    def _mails(self) -> list[str]:
        return [c.kwargs["mail_type"] for c in self.enqueue.call_args_list]


class GuestActivationCronTests(GuestActivationCronFixture):
    """De uren tellen vanaf het betaalmoment; de termijn staat op de wens."""

    def test_na_47_uur_gebeurt_er_niets(self) -> None:
        self._uren_na_betalen(47)

        stats = self._run()

        self.assertEqual((stats.reminded, stats.expired), ([], []))
        self.assertEqual(self._mails(), [])

    def test_na_48_uur_een_herinnering_en_de_eerste_link_blijft_werken(self) -> None:
        self._uren_na_betalen(48)
        oud = make_activation_token(self.intent)

        stats = self._run()

        self.intent.refresh_from_db()
        self.assertEqual(stats.reminded, [self.intent.pk])
        self.assertIsNotNone(self.intent.activation_reminder_sent_at)
        self.assertEqual(self._mails(), ["recurring_activation_reminder"])
        # Regressie koude blik 13 sep 2026: de eerste mail belooft "tot 72 uur".
        oude_link = load_activation_link(oud, self.tenant)
        nieuwe_link = load_activation_link(make_activation_token(self.intent), self.tenant)
        assert oude_link is not None and nieuwe_link is not None
        self.assertEqual((oude_link.state, nieuwe_link.state), (LINK_OPEN, LINK_OPEN))

    def test_tweede_run_geen_tweede_herinnering(self) -> None:
        self._uren_na_betalen(50)
        self._run()

        stats = self._run()

        self.assertEqual(stats.reminded, [])
        self.assertEqual(self._mails(), ["recurring_activation_reminder"])

    def test_na_72_uur_ingetrokken_vervallen_en_gemaild(self) -> None:
        self._uren_na_betalen(72)

        stats = self._run()

        self.intent.refresh_from_db()
        self.mandate.refresh_from_db()
        self.assertEqual(stats.expired, [self.intent.pk])
        self.mollie_customer.mandates.delete.assert_called_once_with("mdt_gast")
        self.assertEqual(self.mandate.status, DirectDebitMandate.STATUS_REVOKED)
        self.assertEqual(self.intent.status, INTENT_STATUS_EXPIRED)
        self.assertEqual(self._mails(), ["recurring_activation_not_started"])

    def test_mollie_plat_blijft_staan_voor_de_volgende_run(self) -> None:
        self._uren_na_betalen(73)
        self.mollie_customer.mandates.delete.side_effect = RequestError("plat")

        stats = self._run()

        self.intent.refresh_from_db()
        self.mandate.refresh_from_db()
        self.assertEqual((stats.expired, stats.retry), ([], [self.intent.pk]))
        self.assertEqual(self.intent.status, INTENT_STATUS_AWAITING_ACTIVATION)
        self.assertEqual(self.mandate.status, DirectDebitMandate.STATUS_AWAITING_ACTIVATION)
        self.assertEqual(self._mails(), [])

        self.mollie_customer.mandates.delete.side_effect = None
        self.assertEqual(self._run().expired, [self.intent.pk])

    def test_dry_run_muteert_niets(self) -> None:
        self._uren_na_betalen(72)

        stats = self._run(dry_run=True)

        self.intent.refresh_from_db()
        self.assertEqual(stats.expired, [self.intent.pk])
        self.assertEqual(self.intent.status, INTENT_STATUS_AWAITING_ACTIVATION)
        self.mollie_customer.mandates.delete.assert_not_called()
        self.assertEqual(self._mails(), [])

    def test_opruimronde_trekt_een_machtiging_van_een_actieve_wens_in(self) -> None:
        schedule = self.intent.activated_schedule
        assert schedule is not None
        RecurringCheckoutIntent.objects.filter(pk=self.intent.pk).update(
            status=INTENT_STATUS_ACTIVATED, activated_at=timezone.now()
        )

        ingetrokken = sweep_orphan_activation_mandates(self.tenant)

        self.mandate.refresh_from_db()
        self.assertEqual(ingetrokken, [self.mandate.pk])
        self.assertEqual(self.mandate.status, DirectDebitMandate.STATUS_REVOKED)

    def test_opruimronde_laat_een_wachtende_wens_staan(self) -> None:
        self.assertEqual(sweep_orphan_activation_mandates(self.tenant), [])
        self.mollie_customer.mandates.delete.assert_not_called()


class ProcessRecurringActivationsCommandTests(GuestActivationCronFixture):
    """Het command loopt de bakkerijen af; een fout bij één stopt de rest niet."""

    def test_fout_bij_een_bakkerij_stopt_de_ronde_niet(self) -> None:
        from core.models import Tenant

        tweede = Tenant.objects.create(name="Tweede", slug="tweede-cron")
        aangeroepen: list[int] = []

        def nep(tenant: Any, now: Any, *, dry_run: bool) -> Any:
            aangeroepen.append(tenant.pk)
            if tenant.pk == self.tenant.pk:
                raise RuntimeError("stuk")
            return MagicMock(reminded=[], expired=[], retry=[], swept=[])

        with (
            patch("core.utils.get_non_demo_tenants", return_value=[self.tenant, tweede]),
            patch(
                "recurring_orders.services.guest_activation_cron.process_guest_activations",
                side_effect=nep,
            ),
        ):
            call_command("process_recurring_activations", stdout=StringIO())

        self.assertEqual(aangeroepen, [self.tenant.pk, tweede.pk])

    def test_dry_run_meldt_zonder_te_muteren(self) -> None:
        self._uren_na_betalen(72)
        uit = StringIO()

        with patch("core.utils.get_non_demo_tenants", return_value=[self.tenant]):
            call_command("process_recurring_activations", "--dry-run", stdout=uit)

        self.intent.refresh_from_db()
        self.assertIn("[DRY RUN]", uit.getvalue())
        self.assertEqual(self.intent.status, INTENT_STATUS_AWAITING_ACTIVATION)


class StuckPendingGuestIntentTests(GuestActivationCronFixture):
    """Regressie tweede koude blik 13 sep 2026: een hangende betaalde gastwens trekt in."""

    def _hangend(self, uur_geleden_betaald: int) -> None:
        from payments.models import Payment

        RecurringCheckoutIntent.objects.filter(pk=self.intent.pk).update(
            status="pending", activated_schedule=None, activation_expires_at=None
        )
        Payment.objects.filter(order=self.order).update(
            paid_at=timezone.now() - timedelta(hours=uur_geleden_betaald)
        )

    def test_na_een_dag_ingetrokken_en_afgewezen_zonder_mail(self) -> None:
        self._hangend(25)

        stats = self._run()

        self.intent.refresh_from_db()
        self.mandate.refresh_from_db()
        self.assertIn(self.intent.pk, stats.swept)
        self.mollie_customer.mandates.delete.assert_called_once_with("mdt_gast")
        self.assertEqual(self.mandate.status, DirectDebitMandate.STATUS_REVOKED)
        self.assertEqual(self.intent.status, "rejected")
        self.assertEqual(self._mails(), [])

    def test_binnen_een_dag_blijft_hij_staan(self) -> None:
        self._hangend(2)

        self.assertEqual(close_stuck_pending_guest_intents(self.tenant, timezone.now()), [])

        self.intent.refresh_from_db()
        self.assertEqual(self.intent.status, "pending")
        self.mollie_customer.mandates.delete.assert_not_called()

    def test_mollie_plat_laat_de_wens_staan(self) -> None:
        self._hangend(25)
        self.mollie_customer.mandates.delete.side_effect = RequestError("plat")

        self._run()

        self.intent.refresh_from_db()
        self.assertEqual(self.intent.status, "pending")

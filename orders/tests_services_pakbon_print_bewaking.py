"""Tests voor de bewaking van gemiste ophaalrondes (commando en meld-service)."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from io import StringIO
from unittest.mock import patch

from django.core import mail
from django.core.mail import EmailMultiAlternatives
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings
from django.utils import timezone

from core.models import ActivityLog, Tenant
from core.test_base import FrozenTimeMixin, LokaleApparatenAanMixin, TwoTenantTestCase
from orders.models import PakbonPrintAlarm, PakbonPrintRun
from orders.services.pakbon_print_agent import (
    issue_pakbon_print_credential,
    revoke_pakbon_print_credential,
)
from orders.services.pakbon_print_run import (
    _mail_gemiste_ophaalronde,
    heeft_run_voor_dag,
    meld_gemiste_ophaalronde,
    registreer_print_run,
    tenants_met_actieve_agent,
)

VANDAAG = date(2026, 5, 6)  # FrozenTimeMixin.FIXED_NOW
_SEND = "notifications.services.send_email"  # lokale import in de service, dus hier patchen


@override_settings(BAKERY_NOTIFICATION_EMAIL="")
class CheckPakbonPrintRunsTests(LokaleApparatenAanMixin, FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.notification_email = "bakker@testbakkerij.nl"
        self.tenant.save(update_fields=["notification_email"])

    def _agent(self, tenant: object | None = None) -> int:
        issued = issue_pakbon_print_credential(
            tenant=tenant or self.tenant,  # type: ignore[arg-type]
            label="printer",
        )
        return int(issued.agent.pk)

    def _call(self, *args: str) -> str:
        stdout = StringIO()
        call_command("check_pakbon_print_runs", *args, stdout=stdout)
        return stdout.getvalue()

    def _alarms(self) -> int:
        return int(PakbonPrintAlarm.objects.for_tenant(self.tenant).count())

    def test_tenant_zonder_agent_krijgt_geen_mail_en_geen_alarm(self) -> None:
        output = self._call()

        self.assertEqual(mail.outbox, [])
        self.assertEqual(self._alarms(), 0)
        self.assertIn("Alle ophaalrondes van 2026-05-06 zijn geweest.", output)

    def test_agent_met_run_van_vandaag_krijgt_geen_mail(self) -> None:
        issued = issue_pakbon_print_credential(tenant=self.tenant, label="printer")
        registreer_print_run(tenant=self.tenant, agent=issued.agent, datum=VANDAAG, aantal=0)

        self._call()

        self.assertEqual(mail.outbox, [])
        self.assertEqual(self._alarms(), 0)

    def test_agent_zonder_run_vandaag_krijgt_een_mail_met_datum_en_knop(self) -> None:
        issued = issue_pakbon_print_credential(tenant=self.tenant, label="printer")
        registreer_print_run(
            tenant=self.tenant, agent=issued.agent, datum=VANDAAG - timedelta(days=1), aantal=3
        )

        output = self._call()

        self.assertEqual(len(mail.outbox), 1)
        bericht = mail.outbox[0]
        assert isinstance(bericht, EmailMultiAlternatives)
        self.assertEqual(bericht.to, ["bakker@testbakkerij.nl"])
        self.assertEqual(
            bericht.subject, "Pakbonnen van woensdag 6 mei 2026 niet opgehaald door de printer"
        )
        html = str(bericht.alternatives[0][0])
        self.assertIn("woensdag 6 mei 2026", html)
        self.assertIn("niet opgehaald door", html)
        self.assertIn("/orders/?from=2026-05-06&amp;to=2026-05-06", html)
        self.assertEqual(self._alarms(), 1)
        self.assertIn(f"{self.tenant.slug}: gemeld", output)
        entry = ActivityLog.objects.for_tenant(self.tenant).get(action="pakbon_print_gemist_gemeld")
        self.assertIsNone(entry.actor)
        self.assertEqual(entry.changes, {"datum": "2026-05-06"})

    def test_tweede_run_dezelfde_dag_stuurt_geen_tweede_mail(self) -> None:
        self._agent()

        self._call()
        output = self._call()

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(self._alarms(), 1)
        self.assertIn(f"{self.tenant.slug}: al_gemeld", output)
        self.assertNotIn("Gemiste ophaalronde gemeld voor", output)
        self.assertIn("Geen nieuwe meldingen", output)

    @override_settings(BAKERY_NOTIFICATION_EMAIL="platform@madeflow.nl")
    def test_leeg_notification_email_valt_terug_op_platformadres(self) -> None:
        self.tenant.notification_email = ""
        self.tenant.save(update_fields=["notification_email"])
        self._agent()

        self._call()

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["platform@madeflow.nl"])

    def test_zonder_enige_ontvanger_niets_versturen_en_geen_marker(self) -> None:
        self.tenant.notification_email = ""
        self.tenant.save(update_fields=["notification_email"])
        self._agent()

        output = self._call()

        self.assertEqual(mail.outbox, [])
        self.assertEqual(self._alarms(), 0)
        self.assertIn(f"{self.tenant.slug}: geen_ontvanger", output)

    def test_mailfout_draait_marker_terug_en_faalt_non_zero(self) -> None:
        self._agent()

        with patch(_SEND, return_value=False), self.assertRaises(CommandError):
            self._call()

        self.assertEqual(self._alarms(), 0)
        self.assertFalse(
            ActivityLog.objects.for_tenant(self.tenant)
            .filter(action="pakbon_print_gemist_gemeld")
            .exists()
        )

    def test_exception_in_het_mailpad_draait_marker_terug_en_stopt_de_loop_niet(self) -> None:
        self.other_tenant.notification_email = "ander@anderbakkerij.nl"
        self.other_tenant.save(update_fields=["notification_email"])
        self._agent()
        self._agent(self.other_tenant)
        echte = __import__(
            "orders.services.pakbon_print_run", fromlist=["x"]
        )._mail_gemiste_ophaalronde

        def faal_bij_eigen_tenant(*, tenant: Tenant, datum: date, ontvanger: str) -> bool:
            if tenant == self.tenant:
                raise RuntimeError("provider kapot")
            return _mail_gemiste_ophaalronde(tenant=tenant, datum=datum, ontvanger=ontvanger)

        with (
            patch(
                "orders.services.pakbon_print_run._mail_gemiste_ophaalronde",
                side_effect=faal_bij_eigen_tenant,
            ),
            self.assertRaises(CommandError),
        ):
            self._call()

        self.assertEqual(self._alarms(), 0)
        self.assertEqual(PakbonPrintAlarm.objects.for_tenant(self.other_tenant).count(), 1)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["ander@anderbakkerij.nl"])

    def test_dry_run_telt_maar_mailt_en_markeert_niet(self) -> None:
        self._agent()

        output = self._call("--dry-run")

        self.assertIn("[dry-run]", output)
        self.assertIn(self.tenant.slug, output)
        self.assertEqual(mail.outbox, [])
        self.assertEqual(self._alarms(), 0)

    def test_datum_overschrijft_vandaag(self) -> None:
        issued = issue_pakbon_print_credential(tenant=self.tenant, label="printer")
        registreer_print_run(tenant=self.tenant, agent=issued.agent, datum=VANDAAG, aantal=2)
        gisteren = VANDAAG - timedelta(days=1)

        self._call("--datum", gisteren.isoformat())

        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("dinsdag 5 mei 2026", mail.outbox[0].subject)
        self.assertEqual(PakbonPrintAlarm.objects.for_tenant(self.tenant).get().datum, gisteren)

    def test_toekomstdatum_alleen_met_dry_run(self) -> None:
        self._agent()
        morgen = (VANDAAG + timedelta(days=1)).isoformat()

        with self.assertRaisesMessage(CommandError, "alleen met --dry-run"):
            self._call("--datum", morgen)
        self.assertEqual(self._alarms(), 0)
        self.assertEqual(mail.outbox, [])

        output = self._call("--datum", morgen, "--dry-run")
        self.assertIn("[dry-run]", output)
        self.assertEqual(self._alarms(), 0)

    def test_tweede_run_na_mailfout_mailt_alsnog(self) -> None:
        self._agent()
        with patch(_SEND, return_value=False), self.assertRaises(CommandError):
            self._call()
        self.assertEqual(self._alarms(), 0)

        output = self._call()

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(self._alarms(), 1)
        self.assertIn(f"{self.tenant.slug}: gemeld", output)

    def test_run_die_de_avond_ervoor_is_opgehaald_telt_niet_voor_die_dag(self) -> None:
        issued = issue_pakbon_print_credential(tenant=self.tenant, label="printer")
        morgen = VANDAAG + timedelta(days=1)
        run = registreer_print_run(tenant=self.tenant, agent=issued.agent, datum=morgen, aantal=2)
        self.assertFalse(heeft_run_voor_dag(self.tenant, morgen))

        begin_morgen = timezone.make_aware(datetime.combine(morgen, time.min))
        PakbonPrintRun.objects.for_tenant(self.tenant).filter(pk=run.pk).update(
            opgehaald_op=begin_morgen + timedelta(hours=5)
        )
        self.assertTrue(heeft_run_voor_dag(self.tenant, morgen))

    def test_ingetrokken_agent_telt_niet_als_actief(self) -> None:
        agent_id = self._agent()
        self.assertTrue(revoke_pakbon_print_credential(tenant=self.tenant, agent_id=agent_id))

        self._call()

        self.assertEqual(mail.outbox, [])
        self.assertEqual(list(tenants_met_actieve_agent()), [])

    def test_tenant_a_krijgt_geen_mail_over_runs_van_tenant_b(self) -> None:
        self.other_tenant.notification_email = "ander@anderbakkerij.nl"
        self.other_tenant.save(update_fields=["notification_email"])
        issued_a = issue_pakbon_print_credential(tenant=self.tenant, label="printer")
        self._agent(self.other_tenant)
        registreer_print_run(tenant=self.tenant, agent=issued_a.agent, datum=VANDAAG, aantal=1)

        self._call()

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["ander@anderbakkerij.nl"])
        self.assertTrue(heeft_run_voor_dag(self.tenant, VANDAAG))
        self.assertFalse(heeft_run_voor_dag(self.other_tenant, VANDAAG))
        self.assertFalse(heeft_run_voor_dag(None, VANDAAG))
        self.assertEqual(
            list(tenants_met_actieve_agent()),
            sorted([self.tenant, self.other_tenant], key=lambda t: t.pk),
        )

    def test_meld_service_direct_geeft_al_gemeld_bij_bestaande_marker(self) -> None:
        PakbonPrintAlarm.objects.create(tenant=self.tenant, datum=VANDAAG)

        self.assertEqual(meld_gemiste_ophaalronde(tenant=self.tenant, datum=VANDAAG), "al_gemeld")
        self.assertEqual(mail.outbox, [])

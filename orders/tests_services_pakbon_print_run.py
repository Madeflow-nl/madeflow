"""Tests voor het registreren van ophaalrondes van de pakbon-print-agent."""

from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import MagicMock, patch

from django.db.models import ProtectedError
from django.utils import timezone

from core.models import ActivityLog
from core.test_base import FrozenTimeMixin, LokaleApparatenAanMixin, TwoTenantTestCase
from orders.models import PakbonPrintRun
from orders.services.pakbon_print_agent import issue_pakbon_print_credential
from orders.services.pakbon_print_run import registreer_print_run


class RegistreerPrintRunTests(LokaleApparatenAanMixin, FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.vandaag = timezone.localdate()
        self.agent = issue_pakbon_print_credential(tenant=self.tenant, label="printer").agent
        self.other_agent = issue_pakbon_print_credential(
            tenant=self.other_tenant, label="printer"
        ).agent

    def _runs(self) -> list[PakbonPrintRun]:
        return list(PakbonPrintRun.objects.for_tenant(self.tenant))

    def test_run_wordt_vastgelegd_met_activitylog_zonder_klantdata(self) -> None:
        run = registreer_print_run(
            tenant=self.tenant, agent=self.agent, datum=self.vandaag, aantal=12
        )

        self.assertEqual(self._runs(), [run])
        self.assertEqual(run.agent_id, self.agent.pk)
        self.assertEqual(run.datum, self.vandaag)
        self.assertEqual(run.aantal_pakbonnen, 12)
        self.assertIsNotNone(run.opgehaald_op)
        self.assertIn("12 pakbonnen", str(run))

        entry = ActivityLog.objects.for_tenant(self.tenant).get(action="pakbon_print_opgehaald")
        self.assertIsNone(entry.actor)
        self.assertEqual(entry.target_type, "pakbon_print_run")
        self.assertEqual(entry.target_id, run.pk)
        self.assertEqual(entry.changes, {"datum": self.vandaag.isoformat(), "aantal": 12})

    def test_lege_dag_en_tweede_run_op_dezelfde_dag_zijn_eigen_rijen(self) -> None:
        eerste = registreer_print_run(
            tenant=self.tenant, agent=self.agent, datum=self.vandaag, aantal=0
        )
        tweede = registreer_print_run(
            tenant=self.tenant, agent=self.agent, datum=self.vandaag, aantal=0
        )

        self.assertNotEqual(eerste.pk, tweede.pk)
        self.assertEqual(len(self._runs()), 2)
        self.assertEqual(
            ActivityLog.objects.for_tenant(self.tenant)
            .filter(action="pakbon_print_opgehaald")
            .count(),
            2,
        )

    def test_datum_in_het_verleden_mag(self) -> None:
        gisteren = self.vandaag - timedelta(days=1)

        run = registreer_print_run(tenant=self.tenant, agent=self.agent, datum=gisteren, aantal=3)

        self.assertEqual(run.datum, gisteren)

    def test_agent_van_andere_tenant_faalt_gesloten_zonder_write(self) -> None:
        with self.assertRaisesMessage(ValueError, "hoort niet bij deze tenant"):
            registreer_print_run(
                tenant=self.tenant, agent=self.other_agent, datum=self.vandaag, aantal=1
            )

        self.assertEqual(self._runs(), [])
        self.assertFalse(PakbonPrintRun.objects.for_tenant(self.other_tenant).exists())
        self.assertFalse(
            ActivityLog.objects.filter(action="pakbon_print_opgehaald").exists()  # tenant-unscoped
        )

    def test_tenant_none_en_negatief_aantal_falen_zonder_write(self) -> None:
        with self.assertRaisesMessage(ValueError, "vereist een tenant"):
            registreer_print_run(tenant=None, agent=self.agent, datum=self.vandaag, aantal=1)
        with self.assertRaisesMessage(ValueError, "niet negatief"):
            registreer_print_run(
                tenant=self.tenant, agent=self.agent, datum=self.vandaag, aantal=-1
            )

        self.assertEqual(self._runs(), [])

    @patch("orders.services.pakbon_print_run.log_activity")
    def test_logfout_rolt_run_terug(self, log_activity: MagicMock) -> None:
        log_activity.side_effect = RuntimeError("audit unavailable")

        with self.assertRaisesMessage(RuntimeError, "audit unavailable"):
            registreer_print_run(tenant=self.tenant, agent=self.agent, datum=self.vandaag, aantal=1)

        self.assertEqual(self._runs(), [])

    def test_agent_met_runs_kan_niet_verwijderd_worden(self) -> None:
        registreer_print_run(tenant=self.tenant, agent=self.agent, datum=date(2026, 5, 6), aantal=1)

        with self.assertRaises(ProtectedError):
            self.agent.delete()

"""Operatorcontract voor het provisioningcommando van de pakbon-print-agent."""

from __future__ import annotations

from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError

from core.models import ActivityLog
from core.test_base import LokaleApparatenAanMixin, TwoTenantTestCase
from orders.models import PakbonPrintAgent
from orders.services.pakbon_print_agent import issue_pakbon_print_credential

_RAW_SECRET = "pba_" + "A" * 43
_TOKEN_URLSAFE = "orders.services.pakbon_print_agent.secrets.token_urlsafe"
_ACTIONS = ("pakbon_print_agent_created", "pakbon_print_agent_revoked")


class ProvisionPakbonPrintAgentCommandTests(LokaleApparatenAanMixin, TwoTenantTestCase):
    def _call(self, *args: str) -> tuple[str, str]:
        stdout = StringIO()
        stderr = StringIO()
        call_command("provision_pakbon_print_agent", *args, stdout=stdout, stderr=stderr)
        return stdout.getvalue(), stderr.getvalue()

    @patch(_TOKEN_URLSAFE, return_value="A" * 43)
    def test_issue_toont_secret_precies_eenmaal_en_bewaart_alleen_hash(
        self, _token_urlsafe: object
    ) -> None:
        stdout, stderr = self._call(
            "issue", "--tenant", self.tenant.slug, "--label", "  printer-bakkerij  "
        )

        agent = PakbonPrintAgent.objects.for_tenant(self.tenant).get()
        self.assertEqual(agent.label, "printer-bakkerij")
        lines = stdout.strip().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertIn(f"agent-id={agent.pk}", lines[0])
        self.assertEqual(lines[1], f"Eenmalig secret: {_RAW_SECRET}")
        self.assertEqual(stdout.count(_RAW_SECRET), 1)
        self.assertNotIn(agent.token_hash, stdout)
        self.assertNotIn(_RAW_SECRET, stderr)
        entry = ActivityLog.objects.for_tenant(self.tenant).get(action="pakbon_print_agent_created")
        self.assertEqual(entry.target_id, agent.pk)
        self.assertIsNone(entry.actor)
        self.assertNotIn(_RAW_SECRET, repr(entry.__dict__))

    @patch(_TOKEN_URLSAFE, return_value="A" * 43)
    def test_secret_verschijnt_niet_in_activitylogger(self, _token_urlsafe: object) -> None:
        with patch("core.services.activity_log.logger.info") as log_info:
            stdout, stderr = self._call(
                "issue", "--tenant", self.tenant.slug, "--label", "printer-bakkerij"
            )

        self.assertEqual(stdout.count(_RAW_SECRET), 1)
        self.assertNotIn(_RAW_SECRET, repr(log_info.call_args_list))
        self.assertNotIn(_RAW_SECRET, stderr)

    def test_onbekende_tenant_verandert_niets(self) -> None:
        for args in (
            ("issue", "--tenant", "bestaat-niet", "--label", "printer"),
            ("revoke", "--tenant", "bestaat-niet", "--agent-id", "1", "--confirm"),
        ):
            with self.subTest(args=args), self.assertRaisesMessage(CommandError, "Geen tenant"):
                self._call(*args)

        self.assertFalse(PakbonPrintAgent.objects.exists())
        self.assertFalse(ActivityLog.objects.filter(action__in=_ACTIONS).exists())

    def test_dubbel_actief_label_faalt_zonder_tweede_agent(self) -> None:
        issue_pakbon_print_credential(tenant=self.tenant, label="printer-bakkerij")
        log_count = ActivityLog.objects.count()

        with self.assertRaisesMessage(CommandError, "Er bestaat al een actieve print-agent"):
            self._call("issue", "--tenant", self.tenant.slug, "--label", "Printer-BAKKERIJ")

        self.assertEqual(PakbonPrintAgent.objects.for_tenant(self.tenant).count(), 1)
        self.assertEqual(ActivityLog.objects.count(), log_count)

    def test_service_weigering_wordt_commanderror_zonder_secret(self) -> None:
        with patch(
            "orders.management.commands.provision_pakbon_print_agent.issue_pakbon_print_credential",
            side_effect=ValueError("Er is al een actieve print-agent met label 'x'."),
        ):
            with self.assertRaisesMessage(CommandError, "Er is al een actieve print-agent"):
                self._call("issue", "--tenant", self.tenant.slug, "--label", "x")

        self.assertFalse(PakbonPrintAgent.objects.exists())

    def test_revoke_vergt_confirm_en_trekt_exact_tenantagent_in(self) -> None:
        issued = issue_pakbon_print_credential(tenant=self.tenant, label="printer-bakkerij")

        with self.assertRaisesMessage(CommandError, "vereist --confirm"):
            self._call("revoke", "--tenant", self.tenant.slug, "--agent-id", str(issued.agent.pk))
        issued.agent.refresh_from_db()
        self.assertIsNone(issued.agent.revoked_at)

        stdout, stderr = self._call(
            "revoke", "--tenant", self.tenant.slug, "--agent-id", str(issued.agent.pk), "--confirm"
        )

        issued.agent.refresh_from_db()
        self.assertIsNotNone(issued.agent.revoked_at)
        self.assertIn(f"agent-id={issued.agent.pk}", stdout)
        self.assertNotIn(issued.raw_secret, stdout + stderr)
        self.assertTrue(
            ActivityLog.objects.for_tenant(self.tenant)
            .filter(action="pakbon_print_agent_revoked", target_id=issued.agent.pk)
            .exists()
        )

    def test_cross_tenant_onbekend_en_al_ingetrokken_falen_gelijk_zonder_write(self) -> None:
        issued = issue_pakbon_print_credential(tenant=self.tenant, label="printer-bakkerij")
        revoked = issue_pakbon_print_credential(tenant=self.tenant, label="oud")
        self._call(
            "revoke", "--tenant", self.tenant.slug, "--agent-id", str(revoked.agent.pk), "--confirm"
        )
        log_count = ActivityLog.objects.count()

        messages = []
        for tenant_slug, agent_id in (
            (self.other_tenant.slug, issued.agent.pk),
            (self.other_tenant.slug, 999_999),
            (self.tenant.slug, revoked.agent.pk),
        ):
            with self.assertRaises(CommandError) as caught:
                self._call(
                    "revoke", "--tenant", tenant_slug, "--agent-id", str(agent_id), "--confirm"
                )
            messages.append(str(caught.exception))

        self.assertEqual(len(set(messages)), 1)
        issued.agent.refresh_from_db()
        self.assertIsNone(issued.agent.revoked_at)
        self.assertEqual(ActivityLog.objects.count(), log_count)

    def test_ongeldig_label_en_agent_id_falen_zonder_write(self) -> None:
        for args in (
            ("issue", "--tenant", self.tenant.slug, "--label", "   "),
            ("issue", "--tenant", self.tenant.slug, "--label", "x" * 121),
            ("revoke", "--tenant", self.tenant.slug, "--agent-id", "0", "--confirm"),
            ("revoke", "--tenant", self.tenant.slug, "--agent-id", "abc", "--confirm"),
        ):
            with self.subTest(args=args), self.assertRaises(CommandError):
                self._call(*args)
        self.assertFalse(PakbonPrintAgent.objects.exists())

    def test_geen_actie_verplichte_optie_of_secret_argument_faalt_zonder_write(self) -> None:
        for args in (
            (),
            ("issue", "--tenant", self.tenant.slug),
            ("issue", "--tenant", self.tenant.slug, "--label", "x", "--secret", _RAW_SECRET),
        ):
            with self.subTest(args=args), self.assertRaises(CommandError):
                self._call(*args)
        self.assertFalse(PakbonPrintAgent.objects.exists())

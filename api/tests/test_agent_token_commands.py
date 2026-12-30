"""Platform-noodpad: agent-sleutels uitgeven en intrekken via management-commands."""

from __future__ import annotations

from io import StringIO

from django.core.management import CommandError, call_command

from api.models import AgentToken
from core.models import TenantStaff
from core.test_base import MadeFlowTestCase


class AgentTokenCommandTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_OWNER, is_active=True
        )
        self.user.email = "eigenaar@voorbeeld.test"
        self.user.save()

    def test_uitgeven_toont_het_geheim_een_keer(self) -> None:
        out = StringIO()
        call_command(
            "agent_token_uitgeven",
            "--tenant",
            self.tenant.slug,
            "--eigenaar",
            "eigenaar@voorbeeld.test",
            "--label",
            "Codex test",
            "--scope",
            "bestellingen.lezen",
            stdout=out,
        )
        regels = out.getvalue().strip().splitlines()
        self.assertTrue(regels[-1].startswith("mfa_"))
        self.assertEqual(AgentToken.objects.for_tenant(self.tenant).count(), 1)

    def test_intrekken_vraagt_bevestiging(self) -> None:
        with self.assertRaises(CommandError):
            call_command("agent_token_intrekken", "--tenant", self.tenant.slug, "--sleutel-id", "1")

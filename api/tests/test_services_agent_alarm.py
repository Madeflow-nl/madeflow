"""Alarmmail en pauze van de agent-ingang (ADR-0019, besluit 7)."""

from __future__ import annotations

from django.core import mail

from api.models import AgentLogboek, AgentToken
from api.services import agent_alarm, agent_anker
from core.models import TenantStaff
from core.test_base import MadeFlowTestCase


class AgentAlarmTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        mail.outbox.clear()

    def test_zonder_ontvanger_gaat_alarm_naar_eigenaren(self) -> None:
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_OWNER, is_active=True
        )
        self.user.email = "eigenaar@voorbeeld.test"
        self.user.save()
        agent_alarm.alarm(self.tenant, "rode_lijst", {"tool": "medewerker_toevoegen"})
        self.assertEqual([m.to for m in mail.outbox], [["eigenaar@voorbeeld.test"]])
        regel = AgentLogboek.objects.get(tenant=self.tenant)
        self.assertEqual(regel.na, {"soort": "rode_lijst", "tool": "medewerker_toevoegen"})

    def test_onbekende_soort_faalt(self) -> None:
        with self.assertRaises(ValueError):
            agent_alarm.alarm(self.tenant, "verzonnen")

    def test_pauze_raakt_ingetrokken_sleutels_niet(self) -> None:
        self.assertEqual(agent_anker.pauzeer_sleutels(self.tenant), 0)
        self.assertFalse(AgentToken.objects.filter(gepauzeerd_op__isnull=False).exists())

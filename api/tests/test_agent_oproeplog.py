"""Oproeplog van de agent-ingang en de opruimtaak (ADR-0018 Regel 6, D5)."""

from __future__ import annotations

from datetime import timedelta
from io import StringIO

from django.core.cache import cache
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from api.models import AgentCallLog, AgentLogboekIP, AgentScope
from api.services.agent_token import geef_uit
from core.models import Tenant, TenantStaff
from core.test_base import FrozenTimeMixin, MadeFlowTestCase

PING = "/api/v1/agent/ping/"


@override_settings(AGENT_API_ENABLED=True)
class AgentOproeplogTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_OWNER, is_active=True
        )
        Tenant.objects.filter(pk=self.tenant.pk).update(agent_api_actief=True)
        uit = geef_uit(
            tenant=self.tenant,
            door=self.user,
            label="Claude",
            scopes=[AgentScope.BESTELLINGEN_LEZEN.value],
            dagen=30,
        )
        self.token, self.geheim = uit.token, uit.geheim
        self.api = APIClient()

    def test_geslaagde_aanroep_schrijft_een_regel_zonder_vrije_tekst(self) -> None:
        self.api.get(PING, HTTP_AUTHORIZATION=f"Agent {self.geheim}")
        regel = AgentCallLog.objects.for_tenant(self.tenant).get()
        self.assertEqual(regel.token_id, self.token.pk)
        self.assertEqual(regel.tool, "ping")
        self.assertEqual(regel.status_code, 200)
        self.assertEqual(regel.ids, [])

    def test_foute_sleutel_schrijft_een_regel_zonder_sleutel(self) -> None:
        self.api.get(PING, HTTP_AUTHORIZATION="Agent mfa_" + "x" * 43)
        regel = AgentCallLog.objects.for_tenant(self.tenant).get()
        self.assertIsNone(regel.token_id)
        self.assertEqual(regel.status_code, 401)

    def test_uitgeschakeld_of_geremd_schrijft_niets(self) -> None:
        Tenant.objects.filter(pk=self.tenant.pk).update(agent_api_actief=False)
        self.api.get(PING, HTTP_AUTHORIZATION=f"Agent {self.geheim}")
        self.assertEqual(AgentCallLog.objects.for_tenant(self.tenant).count(), 0)


class AgentOproeplogOpruimenTests(FrozenTimeMixin, MadeFlowTestCase):
    def _regel(self, dagen_oud: int) -> AgentCallLog:
        return AgentCallLog.objects.create(
            tenant=self.tenant,
            tool="ping",
            status_code=200,
            duur_ms=1,
            tijd=timezone.now() - timedelta(days=dagen_oud),
        )

    def test_alleen_ouder_dan_180_dagen_verdwijnt(self) -> None:
        blijft_179 = self._regel(179)
        weg_181 = self._regel(181)
        call_command("agent_oproeplog_opruimen", stdout=StringIO())
        overgebleven = set(
            AgentCallLog.objects.for_tenant(self.tenant).values_list("pk", flat=True)
        )
        self.assertIn(blijft_179.pk, overgebleven)
        self.assertNotIn(weg_181.pk, overgebleven)

    def test_ruwe_ip_adressen_ouder_dan_180_dagen_verdwijnen(self) -> None:
        def ip(dagen_oud: int, volgnummer: int) -> AgentLogboekIP:
            return AgentLogboekIP.objects.create(
                tenant=self.tenant,
                logboek_volgnummer=volgnummer,
                ip="192.0.2.1",
                tijd=timezone.now() - timedelta(days=dagen_oud),
            )

        blijft, weg = ip(179, 1), ip(181, 2)
        call_command("agent_oproeplog_opruimen", stdout=StringIO())

        over = set(AgentLogboekIP.objects.values_list("pk", flat=True))
        self.assertEqual(over, {blijft.pk})
        self.assertNotEqual(blijft.pk, weg.pk)

    def test_opruimen_is_idempotent(self) -> None:
        self._regel(200)
        call_command("agent_oproeplog_opruimen", stdout=StringIO())
        out = StringIO()
        call_command("agent_oproeplog_opruimen", stdout=out)
        self.assertIn("Verwijderd: 0", out.getvalue())

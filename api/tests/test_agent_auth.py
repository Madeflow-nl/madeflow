"""De grens van de agent-ingang (ADR-0018; D3, D6, D9, D10, D11)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from api.models import AgentScope, AgentToken
from api.services.agent_token import geef_uit
from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase

PING = "/api/v1/agent/ping/"


@override_settings(AGENT_API_ENABLED=True)
class AgentAuthTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_OWNER, is_active=True
        )
        Tenant.objects.filter(pk=self.tenant.pk).update(agent_api_actief=True)
        self.tenant.refresh_from_db()
        uit = geef_uit(
            tenant=self.tenant,
            door=self.user,
            label="Claude op laptop",
            scopes=[AgentScope.BESTELLINGEN_LEZEN.value],
            dagen=30,
        )
        self.token, self.geheim = uit.token, uit.geheim
        self.api = APIClient()

    def _ping(self, header: str | None = None) -> Any:
        extra = {"HTTP_AUTHORIZATION": header} if header is not None else {}
        return self.api.get(PING, **extra)

    def test_geldige_sleutel_krijgt_bakkerij_en_rechten(self) -> None:
        resp = self._ping(f"Agent {self.geheim}")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()["rechten"], ["bestellingen.lezen"])
        self.assertEqual(resp["Cache-Control"], "no-store")

    def test_alle_foute_varianten_geven_dezelfde_401(self) -> None:
        bodies = set()
        varianten = [
            None,
            f"Bearer {self.geheim}",
            f"agent {self.geheim}",
            f"Agent {self.geheim} extra",
            "Agent mfa_" + "x" * 43,
            "Agent ",
        ]
        for header in varianten:
            resp = self._ping(header)
            self.assertEqual(resp.status_code, 401, header)
            bodies.add(resp.content)
        self.assertEqual(len(bodies), 1)

    def test_alleen_een_sessie_geeft_401(self) -> None:
        self.assertEqual(self.client.get(PING).status_code, 401)

    def test_ingetrokken_of_verlopen_sleutel_geeft_401(self) -> None:
        AgentToken.objects.filter(pk=self.token.pk).update(
            verloopt_op=timezone.now() - timedelta(seconds=1)
        )
        self.assertEqual(self._ping(f"Agent {self.geheim}").status_code, 401)
        AgentToken.objects.filter(pk=self.token.pk).update(
            verloopt_op=timezone.now() + timedelta(days=1), revoked_at=timezone.now()
        )
        self.assertEqual(self._ping(f"Agent {self.geheim}").status_code, 401)

    def test_maker_zonder_owner_rol_geeft_401(self) -> None:
        TenantStaff.objects.filter(user=self.user).update(role=TenantStaff.ROLE_EMPLOYEE)
        self.assertEqual(self._ping(f"Agent {self.geheim}").status_code, 401)

    def test_sleutel_van_andere_tenant_geeft_401(self) -> None:
        ander = Tenant.objects.create(name="Ander", slug="ander", domain="ander.test")
        AgentToken.objects.filter(pk=self.token.pk).update(tenant=ander)
        self.assertEqual(self._ping(f"Agent {self.geheim}").status_code, 401)

    @override_settings(AGENT_API_ENABLED=False)
    def test_platformschakelaar_uit_geeft_404(self) -> None:
        self.assertEqual(self._ping(f"Agent {self.geheim}").status_code, 404)

    def test_tenantvlag_uit_geeft_404(self) -> None:
        Tenant.objects.filter(pk=self.tenant.pk).update(agent_api_actief=False)
        self.assertEqual(self._ping(f"Agent {self.geheim}").status_code, 404)

    def test_na_tien_fouten_per_minuut_volgt_429_ook_met_goede_sleutel(self) -> None:
        for _ in range(10):
            self.assertEqual(self._ping("Agent mfa_" + "x" * 43).status_code, 401)
        self.assertEqual(self._ping(f"Agent {self.geheim}").status_code, 429)

    def test_rem_per_sleutel_op_lezen(self) -> None:
        for _ in range(60):
            self.assertEqual(self._ping(f"Agent {self.geheim}").status_code, 200)
        self.assertEqual(self._ping(f"Agent {self.geheim}").status_code, 429)

    def test_laatst_gebruikt_hooguit_eens_per_minuut(self) -> None:
        self._ping(f"Agent {self.geheim}")
        self.token.refresh_from_db()
        eerste = self.token.last_used_at
        self.assertIsNotNone(eerste)
        self._ping(f"Agent {self.geheim}")
        self.token.refresh_from_db()
        self.assertEqual(self.token.last_used_at, eerste)

    def test_post_op_ping_mag_niet(self) -> None:
        resp = self.api.post(PING, HTTP_AUTHORIZATION=f"Agent {self.geheim}")
        self.assertEqual(resp.status_code, 405)

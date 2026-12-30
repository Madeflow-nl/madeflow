"""Leesregister van de brede agent-sleutel (ADR-0019)."""

from __future__ import annotations

from typing import Any

from api.services import agent_lezen_beheer
from api.services.agent_lezen_beheer import LeesFout, Lezer
from core.models import Tenant
from core.test_base import MadeFlowTestCase


def _lees(tenant: Tenant, params: dict[str, Any]) -> dict[str, Any]:
    return {"bakkerij": tenant.name, "zoek": params.get("tekst", "")}


class AgentLezenBeheerTests(MadeFlowTestCase):
    def tearDown(self) -> None:
        agent_lezen_beheer.LEZERS.pop("test_lees", None)
        super().tearDown()

    def test_geregistreerde_lezer_leest_binnen_de_tenant(self) -> None:
        agent_lezen_beheer.registreer("test_lees", Lezer("test", _lees))
        lezer, uit = agent_lezen_beheer.lees(self.tenant, "test_lees", {"tekst": "brood"})
        self.assertEqual(uit, {"bakkerij": self.tenant.name, "zoek": "brood"})
        self.assertFalse(lezer.bevat_klanttekst)

    def test_onbekende_tool_geeft_404(self) -> None:
        with self.assertRaises(LeesFout) as ctx:
            agent_lezen_beheer.lees(self.tenant, "bestaat_niet", {})
        self.assertEqual(ctx.exception.status, 404)

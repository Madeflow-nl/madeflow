"""Domein planning via de brede agent-sleutel (ADR-0019, COMMIT_11)."""

from __future__ import annotations

import datetime
from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from api.models import AgentLogboek, AgentOntgrendeling, AgentScope
from api.services import agent_terugzetten
from api.services.agent_token import geef_uit
from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase
from products.models import DailyCapacityOverride, DoughPool, DoughPoolOverride, Product

ACTIE = "/api/v1/agent/beheer/actie/"
DAG = datetime.date(2026, 12, 24)


@override_settings(AGENT_API_ENABLED=True)
class AgentPlanningTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_OWNER, is_active=True
        )
        Tenant.objects.filter(pk=self.tenant.pk).update(agent_api_actief=True)
        uitgifte = geef_uit(
            tenant=self.tenant,
            door=self.user,
            label="Claude",
            scopes=[AgentScope.BEHEER.value],
            dagen=30,
        )
        AgentOntgrendeling.objects.create(
            tenant=self.tenant,
            token=uitgifte.token,
            van=timezone.now() - timedelta(minutes=1),
            tot=timezone.now() + timedelta(hours=1),
        )
        self.api = APIClient(HTTP_AUTHORIZATION=f"Agent {uitgifte.geheim}")
        self.product = Product.objects.create(tenant=self.tenant, name="Kerststol", sku="KS1")
        self.pot = DoughPool.objects.create(tenant=self.tenant, name="Stoldeeg")

    def _actie(self, tool: str, params: dict[str, Any]) -> Any:
        return self.api.post(ACTIE, {"tool": tool, "params": params}, format="json")

    def _terug(self, tool: str) -> bool:
        regel = AgentLogboek.objects.filter(tenant=self.tenant, tool=tool).latest("volgnummer")
        return agent_terugzetten.zet_terug(self.tenant, regel.volgnummer, self.user).gelukt

    def test_daglimiet_zetten_en_terug_naar_vast(self) -> None:
        resp = self._actie(
            "daglimiet_zetten",
            {"product_id": self.product.pk, "datum": DAG.isoformat(), "limiet": 40},
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()["zin"], "Kerststol op 24-12-2026: daglimiet vast wordt 40")
        self.assertEqual(
            DailyCapacityOverride.objects.get(product=self.product, date=DAG).capacity, 40
        )
        self.assertTrue(self._terug("daglimiet_zetten"))
        self.assertFalse(
            DailyCapacityOverride.objects.filter(product=self.product, date=DAG).exists()
        )

    def test_deegpot_kilos_en_terug(self) -> None:
        DoughPoolOverride.objects.create(
            tenant=self.tenant, pool=self.pot, date=DAG, kilos=Decimal("20")
        )
        resp = self._actie(
            "deegpot_kilos_zetten",
            {"deegpot_id": self.pot.pk, "datum": DAG.isoformat(), "kilos": "35"},
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(
            DoughPoolOverride.objects.get(pool=self.pot, date=DAG).kilos, Decimal("35")
        )
        self.assertTrue(self._terug("deegpot_kilos_zetten"))
        self.assertEqual(
            DoughPoolOverride.objects.get(pool=self.pot, date=DAG).kilos, Decimal("20")
        )

    def test_andere_tenant_en_ongeldige_invoer(self) -> None:
        ander = Tenant.objects.create(name="Ander", slug="ander-planning")
        vreemde_pot = DoughPool.objects.create(tenant=ander, name="Vreemd")
        resp = self._actie(
            "deegpot_kilos_zetten",
            {"deegpot_id": vreemde_pot.pk, "datum": DAG.isoformat(), "kilos": "1"},
        )
        self.assertEqual(resp.status_code, 404)
        resp = self._actie(
            "daglimiet_zetten", {"product_id": self.product.pk, "datum": "morgen", "limiet": 1}
        )
        self.assertEqual(resp.status_code, 400)

    def test_deegpotten_lezen(self) -> None:
        resp = self.api.post(
            "/api/v1/agent/beheer/lees/", {"tool": "deegpotten_lezen"}, format="json"
        )
        self.assertEqual(resp.json()["deegpotten"], [{"id": self.pot.pk, "naam": "Stoldeeg"}])

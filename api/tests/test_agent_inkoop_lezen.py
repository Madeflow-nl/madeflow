"""Inkoop-leesroutes: scope, tenant, oproeplog met alleen id's (ADR-0019 Regel 8)."""

from __future__ import annotations

from typing import Any

from django.core.cache import cache
from django.test import override_settings
from rest_framework.test import APIClient

from api.models import AgentCallLog, AgentScope
from api.services.agent_token import geef_uit
from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase
from sourcing.models import Levering, Leveringsregel, Supplier

BASIS = "/api/v1/agent/inkoop/"


@override_settings(AGENT_API_ENABLED=True)
class AgentInkoopLezenApiTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_OWNER, is_active=True
        )
        Tenant.objects.filter(pk=self.tenant.pk).update(agent_api_actief=True)
        self.tenant.refresh_from_db()
        self.inkoop = self._geheim([AgentScope.INKOOP_LEZEN.value], "Inkoop Mac")
        self.bestel = self._geheim([AgentScope.BESTELLINGEN_LEZEN.value], "Claude laptop")
        molen = Supplier.objects.create(tenant=self.tenant, name="Testmolen")
        self.levering = Levering.objects.create(tenant=self.tenant, supplier=molen)
        Leveringsregel.objects.create(levering=self.levering, ruwe_naam="Bloem")

    def _geheim(self, scopes: list[str], label: str) -> str:
        return geef_uit(
            tenant=self.tenant, door=self.user, label=label, scopes=scopes, dagen=30
        ).geheim

    def _get(self, pad: str, geheim: str, **params: str) -> Any:
        return APIClient().get(pad, params, HTTP_AUTHORIZATION=f"Agent {geheim}")

    def test_zoeken_en_lezen_met_inkoopsleutel(self) -> None:
        zoek = self._get(BASIS + "leveringen/", self.inkoop, leverancier="molen")
        lees = self._get(f"{BASIS}leveringen/{self.levering.pk}/", self.inkoop)

        self.assertEqual(zoek.status_code, 200, zoek.content)
        self.assertEqual(zoek.json()["leveringen"][0]["id"], self.levering.pk)
        self.assertEqual(lees.status_code, 200, lees.content)
        self.assertEqual(lees.json()["regels"][0]["ruwe_naam"], "Bloem")
        self.assertEqual(lees["Cache-Control"], "no-store")

    def test_oproeplog_bevat_alleen_ids(self) -> None:
        self._get(BASIS + "leveringen/", self.inkoop, leverancier="molen")

        log = AgentCallLog.objects.get(tool="leveringen_zoeken")
        self.assertEqual(log.ids, [self.levering.pk])
        self.assertNotIn("molen", str(log.__dict__))

    def test_levering_van_andere_tenant_is_404(self) -> None:
        ander = Tenant.objects.create(name="Andere bakkerij", slug="andere-inkoop-api")
        vreemd = Levering.objects.create(tenant=ander)

        resp = self._get(f"{BASIS}leveringen/{vreemd.pk}/", self.inkoop)

        self.assertEqual(resp.status_code, 404)

    def test_ingredienten_zonder_tekst_is_400(self) -> None:
        self.assertEqual(self._get(BASIS + "ingredienten/", self.inkoop).status_code, 400)

    def test_sleutel_zonder_inkoop_lezen_krijgt_403(self) -> None:
        resp = self._get(BASIS + "leveringen/", self.bestel)

        self.assertEqual(resp.status_code, 403)

    def test_inkoopsleutel_op_bestellingenroute_krijgt_403(self) -> None:
        resp = self._get("/api/v1/agent/bestellingen/", self.inkoop, tekst="Korenschoof")

        self.assertEqual(resp.status_code, 403)

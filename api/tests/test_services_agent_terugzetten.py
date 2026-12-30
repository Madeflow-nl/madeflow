"""Logboekscherm, "Zet terug" en vrijgeven na een alarm (ADR-0019, besluit 2a)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from api.models import AgentLogboek, AgentOntgrendeling, AgentScope
from api.services import agent_actie, agent_terugzetten
from api.services.agent_actie import Handler, Kleur, Voorbereid
from api.services.agent_logboek import Regel, schrijf
from api.services.agent_terugzetten import TerugzetFout
from api.services.agent_token import geef_uit
from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase

STAAT: dict[str, int] = {}
URL = reverse("core:settings_tab", kwargs={"tab": "koppelingen"})


def _bereid(tenant: Tenant, params: dict[str, Any]) -> Voorbereid:
    oud, nieuw = STAAT.get("zout", 18), int(params["zout_g"])
    return Voorbereid(
        "recipes.Recipe",
        "1",
        {"zout_g": oud},
        {"zout_g": nieuw},
        lambda: STAAT.__setitem__("zout", nieuw),
        f"Rozijnenbrood: zout {oud} g wordt {nieuw} g",
    )


def _terug(voor: dict[str, Any], object_id: str) -> dict[str, Any]:
    return {"zout_g": voor["zout_g"]}


@override_settings(AGENT_API_ENABLED=True)
class AgentTerugzettenTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        STAAT.clear()
        agent_actie.registreer("test_zout", Handler("recepten", Kleur.GROEN, _bereid, _terug))
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_OWNER, is_active=True
        )
        Tenant.objects.filter(pk=self.tenant.pk).update(agent_api_actief=True)
        self.token = geef_uit(
            tenant=self.tenant,
            door=self.user,
            label="Claude op laptop",
            scopes=[AgentScope.BEHEER.value],
            dagen=30,
        ).token
        AgentOntgrendeling.objects.create(
            tenant=self.tenant,
            token=self.token,
            van=timezone.now() - timedelta(minutes=1),
            tot=timezone.now() + timedelta(hours=1),
        )

    def tearDown(self) -> None:
        agent_actie.REGISTER.pop("test_zout", None)
        super().tearDown()

    def _actie(self, zout: int) -> int:
        agent_actie.voer_uit(self.token, "test_zout", {"zout_g": zout}, None)
        return int(
            AgentLogboek.objects.filter(tenant=self.tenant, tool="test_zout")
            .latest("volgnummer")
            .volgnummer
        )

    def test_zet_terug_herstelt_en_schrijft_een_nieuwe_regel(self) -> None:
        nr = self._actie(22)
        uit = agent_terugzetten.zet_terug(self.tenant, nr, self.user)
        self.assertTrue(uit.gelukt)
        self.assertEqual(STAAT["zout"], 18)
        terug = AgentLogboek.objects.get(tenant=self.tenant, terugzetting_van=nr)
        self.assertEqual(terug.maker_id, self.user.pk)
        with self.assertRaises(TerugzetFout):
            agent_terugzetten.zet_terug(self.tenant, nr, self.user)

    def test_geweigerd_als_een_mens_het_daarna_aanpaste(self) -> None:
        nr = self._actie(22)
        STAAT["zout"] = 21  # de bakker paste het daarna zelf aan
        uit = agent_terugzetten.zet_terug(self.tenant, nr, self.user)
        self.assertFalse(uit.gelukt)
        self.assertEqual(uit.verschil, [("zout_g", 22, 21)])
        self.assertEqual(STAAT["zout"], 21)

    def test_pagina_in_bakkerstaal_zonder_anker_en_met_knop(self) -> None:
        self._actie(22)
        schrijf(self.tenant, Regel(tool="anker", domein="beveiliging", uitkomst="info"))
        _, rijen = agent_terugzetten.pagina(self.tenant, 1)
        self.assertEqual([r.zin for r in rijen], ["Rozijnenbrood: zout 18 g wordt 22 g"])
        self.assertTrue(rijen[0].kan_terugzetten)
        self.assertEqual(rijen[0].wijzigingen, [("zout_g", 18, 22)])

    def test_ketenstatus_en_vrijgeven(self) -> None:
        self.assertTrue(agent_terugzetten.keten_status(self.tenant)["gaaf"])
        self.token.gepauzeerd_op = timezone.now()
        self.token.save()
        self.assertFalse(agent_terugzetten.keten_status(self.tenant)["gaaf"])
        self.assertEqual(agent_terugzetten.geef_vrij(self.tenant, self.user), 1)
        self.token.refresh_from_db()
        self.assertIsNone(self.token.gepauzeerd_op)

    def test_regel_van_een_andere_tenant_kan_niet(self) -> None:
        ander = Tenant.objects.create(name="Ander", slug="ander-terug")
        regel = schrijf(ander, Regel(tool="test_zout", domein="recepten", uitkomst="gelukt"))
        with self.assertRaises(TerugzetFout):
            agent_terugzetten.zet_terug(self.tenant, regel.volgnummer + 99, self.user)

    def test_medewerker_kan_niet_terugzetten(self) -> None:
        nr = self._actie(22)
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_EMPLOYEE
        )
        self.client.post(URL, {"agent_terugzetten": nr})
        self.assertEqual(STAAT["zout"], 22)

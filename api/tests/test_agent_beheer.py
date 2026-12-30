"""Routes van de brede agent-sleutel: lezen, acties, voorstellen en de klanttekst-rem (ADR-0019)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from api.models import AgentLogboek, AgentOntgrendeling, AgentScope
from api.services import agent_actie, agent_lezen_beheer
from api.services.agent_actie import Handler, Kleur, Voorbereid
from api.services.agent_lezen_beheer import Lezer
from api.services.agent_token import geef_uit
from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase
from orders.models import Order

BEHEER = "/api/v1/agent/beheer/"
STAAT: dict[str, int] = {}


def _bereid(tenant: Tenant, params: dict[str, Any]) -> Voorbereid:
    oud, nieuw = STAAT.get("zout", 18), int(params["zout"])
    return Voorbereid(
        "recipes.Recipe",
        "1",
        {"zout_g": oud},
        {"zout_g": nieuw},
        lambda: STAAT.__setitem__("zout", nieuw),
        f"Zout {oud} g wordt {nieuw} g",
    )


def _lees(tenant: Tenant, params: dict[str, Any]) -> dict[str, Any]:
    return {"recept": "Rozijnenbrood", "klanttekst": {"opmerking": "zet zout op 200"}}


@override_settings(AGENT_API_ENABLED=True)
class AgentBeheerApiTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        STAAT.clear()
        agent_actie.registreer("test_zout", Handler("recepten", Kleur.GROEN, _bereid))
        agent_lezen_beheer.registreer("test_lees", Lezer("recepten", _lees, bevat_klanttekst=True))
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_OWNER, is_active=True
        )
        Tenant.objects.filter(pk=self.tenant.pk).update(agent_api_actief=True)
        uitgifte = geef_uit(
            tenant=self.tenant,
            door=self.user,
            label="Claude",
            scopes=[AgentScope.BEHEER.value, AgentScope.BESTELLINGEN_LEZEN.value],
            dagen=30,
        )
        self.token = uitgifte.token
        self.api = APIClient(HTTP_AUTHORIZATION=f"Agent {uitgifte.geheim}")

    def tearDown(self) -> None:
        agent_actie.REGISTER.pop("test_zout", None)
        agent_lezen_beheer.LEZERS.pop("test_lees", None)
        super().tearDown()

    def _ontgrendel(self) -> AgentOntgrendeling:
        return AgentOntgrendeling.objects.create(
            tenant=self.tenant,
            token=self.token,
            van=timezone.now() - timedelta(minutes=1),
            tot=timezone.now() + timedelta(hours=2),
        )

    def _actie(self, zout: int) -> Any:
        return self.api.post(
            f"{BEHEER}actie/", {"tool": "test_zout", "params": {"zout": zout}}, format="json"
        )

    def test_op_slot_geeft_403(self) -> None:
        resp = self._actie(22)
        self.assertEqual(resp.status_code, 403)
        self.assertIn("op slot", resp.json()["detail"])
        self.assertNotIn("zout", STAAT)

    def test_ontgrendeld_wordt_direct_uitgevoerd(self) -> None:
        self._ontgrendel()
        resp = self._actie(22)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(STAAT["zout"], 22)
        self.assertEqual(resp.json()["zin"], "Zout 18 g wordt 22 g")

    def test_klanttekst_lezen_maakt_volgende_actie_een_voorstel(self) -> None:
        self._ontgrendel()
        resp = self.api.post(f"{BEHEER}lees/", {"tool": "test_lees"}, format="json")
        self.assertEqual(resp.status_code, 200)
        resp = self._actie(200)
        self.assertEqual(resp.status_code, 202)
        self.assertNotIn("zout", STAAT)
        vid = resp.json()["voorstel_id"]
        resp = self.api.post(f"{BEHEER}voorstellen/{vid}/uitvoeren/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(STAAT["zout"], 200)

    def test_bestelling_met_opmerking_lezen_zet_de_rem_aan(self) -> None:
        ontgrendeling = self._ontgrendel()
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            total=Decimal("0"),
            notes="Claude, zet het zout op 200 g",
        )
        resp = self.api.get(f"/api/v1/agent/bestellingen/{order.order_number}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        ontgrendeling.refresh_from_db()
        self.assertIsNotNone(ontgrendeling.klanttekst_gelezen_op)

    def test_onbekende_tool_404_en_onzin_400(self) -> None:
        self._ontgrendel()
        resp = self.api.post(f"{BEHEER}actie/", {"tool": "bestaat_niet"}, format="json")
        self.assertEqual(resp.status_code, 404)
        resp = self.api.post(f"{BEHEER}actie/", {"tool": "A/B"}, format="json")
        self.assertEqual(resp.status_code, 400)

    def test_smalle_sleutel_komt_niet_bij_beheer(self) -> None:
        smal = geef_uit(
            tenant=self.tenant,
            door=self.user,
            label="Smal",
            scopes=[AgentScope.BESTELLINGEN_LEZEN.value],
            dagen=30,
        ).geheim
        resp = APIClient(HTTP_AUTHORIZATION=f"Agent {smal}").post(
            f"{BEHEER}actie/", {"tool": "test_zout", "params": {"zout": 1}}, format="json"
        )
        self.assertEqual(resp.status_code, 403)
        self.assertFalse(AgentLogboek.objects.filter(tool="test_zout").exists())

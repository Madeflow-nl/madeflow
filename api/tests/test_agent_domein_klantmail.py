"""Domein klantmail: één klant, altijd een voorstel, rem en logboek zonder adres (ADR-0019)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.core import mail
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from api.agent_domeinen import klantmail
from api.models import AgentInstelling, AgentLogboek, AgentOntgrendeling, AgentScope
from api.services.agent_logboek import Regel, schrijf
from api.services.agent_token import geef_uit
from core.models import Tenant, TenantStaff
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order

ACTIE = "/api/v1/agent/beheer/actie/"
TEKST = "Hoi,\n\nJe kerststol ligt vanaf 23 december klaar.\n\nTot dan!"


@override_settings(AGENT_API_ENABLED=True)
class AgentKlantmailTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_OWNER, is_active=True
        )
        Tenant.objects.filter(pk=self.tenant.pk).update(agent_api_actief=True)
        AgentInstelling.objects.create(
            tenant=self.tenant,
            anker_ontvanger="eigenaar@voorbeeld.test",
            mail_groet="Warme groet,\nJoke",
        )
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
        self.customer.email = "klant@voorbeeld.test"
        self.customer.save()
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            pickup_date=timezone.localdate() + timedelta(days=1),
            total=Decimal("10"),
        )
        mail.outbox.clear()

    def _actie(self, params: dict[str, Any]) -> Any:
        return self.api.post(ACTIE, {"tool": "klant_mailen", "params": params}, format="json")

    def _params(self, **extra: str) -> dict[str, str]:
        return {
            "bestelnummer": str(self.order.order_number),
            "onderwerp": "Je kerststol",
            "tekst": TEKST,
            **extra,
        }

    def test_voorstel_eerst_daarna_een_mail_aan_alleen_de_klant(self) -> None:
        resp = self._actie(self._params())
        self.assertEqual(resp.status_code, 202, resp.content)
        self.assertEqual(resp.json()["na"]["tekst"], TEKST)
        self.assertEqual(mail.outbox, [])
        vid = resp.json()["voorstel_id"]
        resp = self.api.post(f"/api/v1/agent/beheer/voorstellen/{vid}/uitvoeren/")
        self.assertEqual(resp.status_code, 200, resp.content)
        klant = [m for m in mail.outbox if m.to == ["klant@voorbeeld.test"]]
        self.assertEqual(len(klant), 1)
        self.assertIn("Warme groet", str(klant[0].message()))
        self.assertTrue(any(m.subject.startswith("[MadeFlow-alarm]") for m in mail.outbox))
        self.assertNotIn(
            "klant@voorbeeld.test", str(list(AgentLogboek.objects.values("voor", "na")))
        )

    def test_mailadres_in_de_tekst_wordt_geweigerd(self) -> None:
        resp = self._actie(self._params(tekst="Mail me op iemand@elders.test"))
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(mail.outbox, [])

    def test_klant_zonder_adres_en_vreemde_bestelling(self) -> None:
        self.customer.email = ""
        self.customer.save()
        self.assertEqual(self._actie(self._params()).status_code, 409)
        self.assertEqual(self._actie(self._params(bestelnummer="NIET-VAN-ONS")).status_code, 404)

    def test_hooguit_tien_per_dag(self) -> None:
        for _ in range(klantmail.PER_DAG):
            schrijf(self.tenant, Regel(tool="klant_mailen", domein="klantmail", uitkomst="gelukt"))
        self.assertEqual(self._actie(self._params()).status_code, 429)

    def test_groet_valt_terug_op_bakkerijnaam(self) -> None:
        AgentInstelling.objects.filter(tenant=self.tenant).update(mail_groet="")
        self.assertEqual(klantmail.groet(self.tenant), f"Groet,\n{self.tenant.name}")

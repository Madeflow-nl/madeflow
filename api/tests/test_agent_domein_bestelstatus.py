"""Domein bestelstatus via de brede agent-sleutel: altijd een voorstel (ADR-0019, COMMIT_13)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.core import mail
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from api.models import AgentOntgrendeling, AgentScope
from api.services.agent_token import geef_uit
from core.models import Tenant, TenantStaff
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order

ACTIE = "/api/v1/agent/beheer/actie/"


@override_settings(AGENT_API_ENABLED=True)
class AgentBestelstatusTests(FrozenTimeMixin, MadeFlowTestCase):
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
        return self.api.post(ACTIE, {"tool": "status_zetten", "params": params}, format="json")

    def test_status_is_voorstel_en_na_bevestigen_zonder_mail(self) -> None:
        resp = self._actie({"bestelnummer": self.order.order_number, "status": "ready_pickup"})
        self.assertEqual(resp.status_code, 202, resp.content)
        self.assertIn("zonder mail aan de klant", resp.json()["zin"])
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "processing")
        vid = resp.json()["voorstel_id"]
        resp = self.api.post(f"/api/v1/agent/beheer/voorstellen/{vid}/uitvoeren/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "ready_pickup")
        self.assertEqual(mail.outbox, [])

    def test_geld_statussen_niet_toegestaan(self) -> None:
        for status in ("refunded", "failed", "pending"):
            with self.subTest(status=status):
                resp = self._actie({"bestelnummer": self.order.order_number, "status": status})
                self.assertEqual(resp.status_code, 400)

    def test_bestelling_van_andere_tenant_niet_gevonden(self) -> None:
        resp = self._actie({"bestelnummer": "BESTAAT-NIET", "status": "completed"})
        self.assertEqual(resp.status_code, 404)

    def test_zelfde_status_geeft_409(self) -> None:
        resp = self._actie({"bestelnummer": self.order.order_number, "status": "processing"})
        self.assertEqual(resp.status_code, 409)

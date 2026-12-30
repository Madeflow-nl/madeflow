"""Domein website-inhoud: pagina's en FAQ via voorstel (ADR-0019, COMMIT_12b)."""

from __future__ import annotations

from datetime import timedelta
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
from pages.models import Page
from shop.models import FaqItem

ACTIE = "/api/v1/agent/beheer/actie/"


@override_settings(AGENT_API_ENABLED=True)
class AgentInhoudTests(MadeFlowTestCase):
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
        self.page = Page.objects.create(
            tenant=self.tenant,
            title="Over ons",
            slug="over-ons",
            page_type=Page.TYPE_CONTENT,
            content="<p>Oud</p>",
        )
        self.faq = FaqItem.objects.create(tenant=self.tenant, question="Wanneer open?", answer="Za")

    def _uitvoeren(self, tool: str, params: dict[str, Any]) -> Any:
        resp = self.api.post(ACTIE, {"tool": tool, "params": params}, format="json")
        self.assertEqual(resp.status_code, 202, resp.content)
        vid = resp.json()["voorstel_id"]
        return self.api.post(f"/api/v1/agent/beheer/voorstellen/{vid}/uitvoeren/")

    def test_pagina_tekst_via_voorstel_en_terug(self) -> None:
        resp = self._uitvoeren(
            "pagina_wijzigen", {"pagina_id": self.page.pk, "content": "<p>Nieuw</p>"}
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.page.refresh_from_db()
        self.assertEqual(self.page.content, "<p>Nieuw</p>")
        self.assertEqual(self.page.title, "Over ons")
        regel = AgentLogboek.objects.get(
            tenant=self.tenant, tool="pagina_wijzigen", uitkomst="gelukt"
        )
        self.assertTrue(
            agent_terugzetten.zet_terug(self.tenant, regel.volgnummer, self.user).gelukt
        )
        self.page.refresh_from_db()
        self.assertEqual(self.page.content, "<p>Oud</p>")

    def test_faq_via_voorstel(self) -> None:
        resp = self._uitvoeren("faq_wijzigen", {"faq_id": self.faq.pk, "answer": "Za en zo"})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.faq.refresh_from_db()
        self.assertEqual((self.faq.question, self.faq.answer), ("Wanneer open?", "Za en zo"))

    def test_systeempagina_inhoud_en_vreemde_ids(self) -> None:
        Page.objects.filter(pk=self.page.pk).update(is_system=True)
        resp = self.api.post(
            ACTIE,
            {"tool": "pagina_wijzigen", "params": {"pagina_id": self.page.pk, "content": "x"}},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)
        ander = Tenant.objects.create(name="Ander", slug="ander-inhoud")
        vreemd = FaqItem.objects.create(tenant=ander, question="Geheim?")
        resp = self.api.post(
            ACTIE,
            {"tool": "faq_wijzigen", "params": {"faq_id": vreemd.pk, "answer": "x"}},
            format="json",
        )
        self.assertEqual(resp.status_code, 404)

    def test_lezen(self) -> None:
        resp = self.api.post("/api/v1/agent/beheer/lees/", {"tool": "faq_lezen"}, format="json")
        self.assertEqual(resp.json()["faq"][0]["vraag"], "Wanneer open?")
        resp = self.api.post(
            "/api/v1/agent/beheer/lees/",
            {"tool": "paginas_lezen", "params": {"pagina_id": self.page.pk}},
            format="json",
        )
        self.assertEqual(resp.json()["content"], "<p>Oud</p>")

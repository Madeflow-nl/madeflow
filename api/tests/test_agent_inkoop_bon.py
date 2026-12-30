"""Inkoop-schrijfroutes over HTTP: multipart-PDF, groottegrens, 409, scope (ADR-0019 Regel 8)."""

from __future__ import annotations

import tempfile
from typing import Any
from unittest.mock import patch

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from rest_framework.test import APIClient

from api.models import AgentCallLog, AgentScope
from api.services.agent_token import geef_uit
from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase
from sourcing.models import Levering, LeveringStatus

BASIS = "/api/v1/agent/inkoop/"
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


@override_settings(AGENT_API_ENABLED=True, MEDIA_ROOT=tempfile.mkdtemp())
class AgentInkoopBonApiTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_OWNER, is_active=True
        )
        Tenant.objects.filter(pk=self.tenant.pk).update(agent_api_actief=True)
        self.tenant.refresh_from_db()
        self.schrijf = self._geheim(
            [AgentScope.INKOOP_LEZEN.value, AgentScope.INKOOP_SCHRIJVEN.value]
        )
        self.lees = self._geheim([AgentScope.INKOOP_LEZEN.value], label="Alleen lezen")

    def _geheim(self, scopes: list[str], label: str = "Inkoop Mac") -> str:
        return geef_uit(
            tenant=self.tenant, door=self.user, label=label, scopes=scopes, dagen=30
        ).geheim

    def _post(self, pad: str, geheim: str, data: Any = None) -> Any:
        return APIClient().post(
            BASIS + pad, data or {}, format="multipart", HTTP_AUTHORIZATION=f"Agent {geheim}"
        )

    def test_pdf_geeft_201_met_levering_id(self) -> None:
        pdf = SimpleUploadedFile("bon.pdf", PDF, content_type="application/pdf")

        with patch("sourcing.services.bon_aanbieden.kick_parse_pakbon"):
            resp = self._post("bonnen/", self.schrijf, {"foto": pdf})

        self.assertEqual(resp.status_code, 201, resp.content)
        levering = Levering.objects.get(pk=resp.json()["id"])
        self.assertEqual(levering.tenant, self.tenant)
        self.assertEqual(AgentCallLog.objects.get(tool="bon_aanbieden").ids, [levering.pk])

    def test_groter_dan_25_mb_is_400(self) -> None:
        groot = SimpleUploadedFile("bon.pdf", PDF + b"0" * (25 * 1024 * 1024), "application/pdf")

        resp = self._post("bonnen/", self.schrijf, {"foto": groot})

        self.assertEqual(resp.status_code, 400)
        self.assertFalse(Levering.objects.exists())

    def test_annuleren_van_bevestigde_levering_is_409(self) -> None:
        levering = Levering.objects.create(tenant=self.tenant, status=LeveringStatus.BEVESTIGD)

        resp = self._post(f"leveringen/{levering.pk}/annuleren/", self.schrijf)

        self.assertEqual(resp.status_code, 409)
        self.assertIn("concept", resp.json()["fout"])

    def test_leessleutel_kan_niet_schrijven(self) -> None:
        levering = Levering.objects.create(tenant=self.tenant)

        resp = self._post(f"leveringen/{levering.pk}/annuleren/", self.lees)

        self.assertEqual(resp.status_code, 403)
        levering.refresh_from_db()
        self.assertEqual(levering.status, LeveringStatus.CONCEPT)

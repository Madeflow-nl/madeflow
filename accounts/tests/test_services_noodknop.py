"""Noodknop en bulk-lezen-bewaking (docs/features/beveiligingsmeldingen.md)."""

from __future__ import annotations

from datetime import timedelta
from io import StringIO
from typing import Any

from django.core.cache import cache
from django.core.management import call_command
from django.http import HttpRequest, HttpResponse
from django.test import RequestFactory, override_settings
from django.utils import timezone

from accounts.middleware_bulk_lezen import BulkLezenMiddleware
from accounts.services.noodknop import druk_noodknop
from accounts.services.session_security import session_is_current
from api.authentication.oven_screen import OvenScreenPrincipal
from api.models import AgentScope, AgentToken
from core.test_base import MadeFlowTestCase


class NoodknopTests(MadeFlowTestCase):
    def _sleutel(self) -> AgentToken:
        return AgentToken.objects.create(
            tenant=self.tenant,
            uitgegeven_door=self.user,
            label="Claude op laptop",
            token_hash="b" * 64,
            prefix="mfa_nood",
            scopes=[AgentScope.BESTELLINGEN_LEZEN],
            verloopt_op=timezone.now() + timedelta(days=30),
        )

    def _request(self) -> HttpRequest:
        request = RequestFactory().get("/")
        request.session = self.client.session
        return request

    def test_logt_iedereen_uit_en_pauzeert_sleutels(self) -> None:
        sleutel = self._sleutel()
        request = self._request()
        self.assertTrue(session_is_current(request, self.user))

        uitslag = druk_noodknop("test")

        self.assertFalse(session_is_current(request, self.user))
        sleutel.refresh_from_db()
        self.assertIsNotNone(sleutel.gepauzeerd_op)
        self.assertIsNone(sleutel.revoked_at)
        self.assertGreaterEqual(uitslag.gebruikers, 1)
        self.assertEqual(uitslag.sleutels, 1)

    def test_ingelogde_pagina_valt_terug_naar_login(self) -> None:
        self.assertEqual(self.client.get("/orders/").status_code, 200)
        druk_noodknop("test")
        self.assertEqual(self.client.get("/orders/").status_code, 302)

    def test_command_meldt_aantallen(self) -> None:
        uit = StringIO()
        with self.assertLogs("accounts.services.noodknop", level="WARNING") as log:
            call_command("noodknop", "--reden", "proef", stdout=uit)
        self.assertIn("Noodknop ingedrukt", uit.getvalue())
        self.assertIn("beveiliging_noodknop reden=handmatig: proef", log.output[0])


class BulkLezenTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.middleware = BulkLezenMiddleware(lambda request: HttpResponse("ok"))

    def _lees(self, pad: str = "/customers/", methode: str = "get", tenant: object = None) -> None:
        request = getattr(RequestFactory(), methode)(pad)
        request.tenant = tenant
        request.user = self.user
        request.session = self.client.session
        self.middleware(request)

    @override_settings(BEVEILIGING_BULK_DREMPEL=5)
    def test_drempel_drukt_noodknop_een_keer(self) -> None:
        request = RequestFactory().get("/")
        request.session = self.client.session
        with self.assertLogs("accounts.services.noodknop", level="WARNING") as log:
            for _ in range(8):
                self._lees()
        self.assertEqual(len(log.output), 1)
        self.assertIn("automatisch", log.output[0])
        self.assertFalse(session_is_current(request, self.user))

    @override_settings(BEVEILIGING_BULK_DREMPEL=5)
    def test_niet_gevoelige_routes_en_schrijfacties_tellen_niet(self) -> None:
        for _ in range(10):
            self._lees("/products/")
            self._lees("/customers/", methode="post")
            self._lees("/api/v1/agent/bestellingen/")
        request = RequestFactory().get("/")
        request.session = self.client.session
        self.assertTrue(session_is_current(request, self.user))

    @override_settings(BEVEILIGING_BULK_DREMPEL=0)
    def test_export_wordt_gelogd(self) -> None:
        with self.assertLogs("accounts.middleware_bulk_lezen", level="WARNING") as log:
            self._lees("/orders/facturen/export/csv/")
        self.assertIn(f"beveiliging_export gebruiker={self.user.pk}", log.output[0])

    @override_settings(BEVEILIGING_BULK_DREMPEL=1)
    def test_ovenscherm_zonder_gebruiker_telt_niet_en_geeft_geen_fout(self) -> None:
        request = RequestFactory().get("/api/v1/oven-screen/week/")
        apparaat: Any = OvenScreenPrincipal(device_id=1, tenant_id=self.tenant.pk)
        request.user = apparaat
        with self.assertNoLogs("accounts", level="WARNING"):
            response = self.middleware(request)
        self.assertEqual(response.status_code, 200)

    @override_settings(BEVEILIGING_BULK_DREMPEL=5)
    def test_demo_telt_niet_mee(self) -> None:
        """Op een demo logt ook een crawler automatisch in: geen exportalarm, geen noodknop."""
        self.tenant.is_demo = True
        with self.assertNoLogs("accounts", level="INFO"):
            for _ in range(8):
                self._lees("/customers/1/export-statement.pdf", tenant=self.tenant)
        request = RequestFactory().get("/")
        request.session = self.client.session
        self.assertTrue(session_is_current(request, self.user))

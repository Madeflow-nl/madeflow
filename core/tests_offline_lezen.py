"""Tests voor backoffice offline lezen: feature gate, service worker en paginahaak."""

from __future__ import annotations

from django.test import Client

from core.test_base import MadeFlowTestCase
from core.views_offline import offline_sw_versie

SW_URL = "/offline-sw.js"


class OfflineServiceWorkerTests(MadeFlowTestCase):
    def _zet_gate(self, aan: bool) -> None:
        self.tenant.offline_lezen_enabled = aan
        self.tenant.save(update_fields=["offline_lezen_enabled"])

    def test_gate_staat_standaard_uit(self) -> None:
        self.assertFalse(self.tenant.offline_lezen_enabled)

    def test_gate_uit_geeft_opruimscript(self) -> None:
        response = self.client.get(SW_URL)
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("unregister", body)
        self.assertNotIn("netwerkEerst", body)

    def test_gate_aan_geeft_werkend_script(self) -> None:
        self._zet_gate(True)
        response = self.client.get(SW_URL)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response["Content-Type"].startswith("application/javascript"))
        body = response.content.decode()
        self.assertIn("netwerkEerst", body)
        self.assertIn(f"const VERSIE = '{offline_sw_versie()}'", body)
        self.assertNotIn("{{", body)

    def test_script_komt_nooit_uit_de_http_cache(self) -> None:
        self._zet_gate(True)
        response = self.client.get(SW_URL)
        self.assertIn("no-store", response["Cache-Control"])

    def test_uitgelogd_krijgt_opruimscript_ook_met_gate_aan(self) -> None:
        self._zet_gate(True)
        response = Client().get(SW_URL)
        self.assertEqual(response.status_code, 200)
        self.assertIn("unregister", response.content.decode())

    def test_alleen_get(self) -> None:
        self._zet_gate(True)
        response = self.client.post(SW_URL)
        self.assertEqual(response.status_code, 405)

    def test_script_bewaart_nooit_inlog_of_kassapaden(self) -> None:
        self._zet_gate(True)
        body = self.client.get(SW_URL).content.decode()
        for pad in ("'/login'", "'/logout'", "'/account/'", "'/kassa'", "'/admin'"):
            self.assertIn(pad, body)

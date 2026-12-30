"""Tests voor de paginahaak van backoffice offline lezen (base.html)."""

from __future__ import annotations

from core.test_base import MadeFlowTestCase


class OfflinePaginaHaakTests(MadeFlowTestCase):
    def test_gate_aan_zet_haak_op_backofficepagina(self) -> None:
        self.tenant.offline_lezen_enabled = True
        self.tenant.save(update_fields=["offline_lezen_enabled"])
        response = self.client.get("/orders/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-offline-sw="/offline-sw.js"')
        self.assertContains(response, 'id="offline-balk"')
        self.assertContains(response, "js/offline-lezen")

    def test_gate_uit_geen_haak_wel_opruimscript(self) -> None:
        response = self.client.get("/orders/")
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "data-offline-sw")
        self.assertContains(response, "js/offline-lezen")

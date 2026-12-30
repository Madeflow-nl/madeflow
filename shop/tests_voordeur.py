"""Voordeur: de productpagina zegt of de eerste "In mandje" zonder dag eerst de dag vraagt.

Zie ``docs/features/uitverkocht-duidelijk.md`` (C). Het gedrag in de browser zelf staat in
``tests-browser/unit/voordeur.spec.js``.
"""

from __future__ import annotations

import json
from unittest.mock import patch

from django.test import Client, override_settings

from core.middleware import TenantRoutingMiddleware
from core.test_base import MadeFlowTestCase
from shop.services.winkel_voorbeeld import COOKIE, maak_voorbeeld_token

SHOP_DOMAIN = "testbakkerij.nl"


@override_settings(ALLOWED_HOSTS=["*"])
class VoordeurVlagTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = SHOP_DOMAIN
        self.tenant.webshop_dag_vooraf = True
        self.tenant.save(update_fields=["domain", "webshop_dag_vooraf"])
        TenantRoutingMiddleware.invalidate_cache()
        self.bezoeker = Client()

    def _vlag(self, client: Client | None = None) -> bool:
        resp = (client or self.bezoeker).get("/assortiment/?browse=1", HTTP_HOST=SHOP_DOMAIN)
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        start = html.index('id="voordeur-aan"')
        waarde = html[html.index(">", start) + 1 : html.index("</script>", start)]
        return bool(json.loads(waarde))

    def test_aan_bij_eerst_de_dag_vragen(self) -> None:
        self.assertTrue(self._vlag())

    def test_uit_als_de_winkel_direct_opent(self) -> None:
        self.tenant.webshop_dag_vooraf = False
        self.tenant.save(update_fields=["webshop_dag_vooraf"])
        self.assertFalse(self._vlag())

    def test_uit_bij_post_zonder_dag(self) -> None:
        with patch("shop.views.checkout._post_zonder_dag", return_value=True):
            self.assertFalse(self._vlag())

    def test_uit_in_de_demo_rondleiding(self) -> None:
        sessie = self.bezoeker.session
        sessie["demo_tour"] = {"stap": 1}
        sessie.save()
        self.assertFalse(self._vlag())

    def test_uit_via_de_voorbeeldlink_van_een_dichte_winkel(self) -> None:
        self.tenant.winkel_dicht = True
        self.tenant.domain_verified = True
        self.tenant.save(update_fields=["winkel_dicht", "domain_verified"])
        TenantRoutingMiddleware.invalidate_cache()
        self.bezoeker.cookies[COOKIE] = maak_voorbeeld_token(self.tenant)
        self.assertFalse(self._vlag())

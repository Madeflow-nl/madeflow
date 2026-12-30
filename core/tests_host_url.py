"""Tests voor core.services.host_urls.host_url (PUBLIC_URL_SCHEME en PUBLIC_URL_PORT).

Standaard blijft elke link https zonder poort (prod ongewijzigd); een proefinstallatie op de
eigen computer krijgt http met de poort van Caddy (docs/features/zelf-installeren.md).
"""

from __future__ import annotations

from django.test import override_settings

from core.services.host_urls import host_url, kassa_url_for_tenant
from core.test_base import MadeFlowTestCase
from notifications.context.shop_links import bestelling_url


class HostUrlTests(MadeFlowTestCase):
    def test_standaard_https_zonder_poort(self) -> None:
        self.assertEqual(host_url("bakkerij.example"), "https://bakkerij.example")

    @override_settings(PUBLIC_URL_SCHEME="http", PUBLIC_URL_PORT="8080")
    def test_proefinstallatie_http_met_poort(self) -> None:
        self.assertEqual(host_url("proef.localhost"), "http://proef.localhost:8080")

    @override_settings(PUBLIC_URL_SCHEME="http", PUBLIC_URL_PORT="8080")
    def test_tenantlinks_volgen_de_instelling(self) -> None:
        shop = self.tenant.get_shop_domain()
        self.assertEqual(self.tenant.get_shop_url(), f"http://{shop}:8080")
        self.assertTrue(self.tenant.get_backoffice_url().startswith("http://"))
        self.assertTrue(kassa_url_for_tenant(self.tenant).endswith(":8080"))
        self.assertEqual(
            bestelling_url(shop, 7), f"http://{shop}:8080/account/bestellingen/7/wijzig/"
        )

    def test_tenantlinks_standaard_https(self) -> None:
        self.assertEqual(self.tenant.get_shop_url(), f"https://{self.tenant.get_shop_domain()}")

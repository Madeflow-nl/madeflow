"""Mand op de productpagina bij post: laadt de quote-module, anders ongewijzigd (COMMIT_15b)."""

from __future__ import annotations

from django.test import override_settings

from core.test_base import TwoTenantTestCase

URL = "/assortiment/?browse=1"


@override_settings(ALLOWED_HOSTS=["*"])
class MandVerzendingTests(TwoTenantTestCase):
    def _get(self, host: str = "") -> str:
        response = self.client.get(URL, HTTP_HOST=host or self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_post_laadt_module_en_toont_store(self) -> None:
        self.tenant.bezorgdag_kiezen = False
        self.tenant.fulfilment_mode = "pickup_and_delivery"
        self.tenant.save(update_fields=["bezorgdag_kiezen", "fulfilment_mode"])
        html = self._get()
        self.assertIn("js/webshop/mand-verzending.js", html)
        self.assertIn('x-text="$store.verzending.zin"', html)
        self.assertNotIn("bezorging vanaf", html)

    def test_dag_kiezen_ongewijzigd(self) -> None:
        html = self._get()
        self.assertNotIn("mand-verzending.js", html)
        self.assertNotIn("$store.verzending", html)

    def test_andere_tenant_ongewijzigd(self) -> None:
        self.tenant.bezorgdag_kiezen = False
        self.tenant.save(update_fields=["bezorgdag_kiezen"])
        self.assertNotIn("mand-verzending.js", self._get(self.OTHER_DOMAIN))

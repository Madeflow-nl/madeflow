"""De kassa als app: webapp-manifest per zaak (PLAN_KASSA_HANDHELD COMMIT_12, besluit productowner 26 nov 2026).

Chrome haalt het manifest zonder cookies op, dus de view is publiek en geeft alleen publieke velden:
naam, kleuren en icoon van de zaak van deze host. Op een andere host bestaat de route niet.
"""

from __future__ import annotations

import json

from django.test import Client, override_settings

from core.middleware import TenantRoutingMiddleware
from core.test_base import TwoTenantTestCase

URL = "/manifest.webmanifest"


@override_settings(ALLOWED_HOSTS=["*"])
class ManifestTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.name = "Bakkerij Een"
        self.tenant.save(update_fields=["domain", "name"])
        self.other_tenant.domain = "andere.nl"
        self.other_tenant.name = "Bakkerij Twee"
        self.other_tenant.save(update_fields=["domain", "name"])
        TenantRoutingMiddleware.invalidate_cache()
        self.anoniem = Client()

    def _manifest(self, host: str) -> dict[str, object]:
        resp = self.anoniem.get(URL, HTTP_HOST=host)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/manifest+json")
        data: dict[str, object] = json.loads(resp.content)
        return data

    def test_app_zonder_adresbalk_op_de_kassa_host(self) -> None:
        data = self._manifest("kassa.testbakkerij.nl")
        self.assertEqual(data["display"], "standalone")
        self.assertEqual((data["start_url"], data["scope"]), ("/", "/"))
        self.assertIn("Kassa", str(data["name"]))
        icons = data["icons"]
        assert isinstance(icons, list)
        self.assertTrue(any(i["sizes"] == "180x180" for i in icons))
        self.assertTrue(str(data["theme_color"]).startswith("#"))

    def test_elke_zaak_haar_eigen_manifest(self) -> None:
        een = self._manifest("kassa.testbakkerij.nl")
        twee = self._manifest("kassa.andere.nl")
        self.assertIn("Bakkerij Een", str(een["name"]))
        self.assertIn("Bakkerij Twee", str(twee["name"]))
        self.assertNotIn("Bakkerij Een", json.dumps(twee))

    def test_alleen_publieke_velden(self) -> None:
        data = self._manifest("kassa.testbakkerij.nl")
        self.assertEqual(
            set(data),
            {
                "name",
                "short_name",
                "start_url",
                "scope",
                "display",
                "orientation",
                "background_color",
                "theme_color",
                "icons",
            },
        )

    def test_niet_op_de_backoffice(self) -> None:
        resp = self.anoniem.get(URL, HTTP_HOST="testbakkerij.nl")
        self.assertEqual(resp.status_code, 404)

    def test_login_verwijst_naar_het_manifest(self) -> None:
        html = self.anoniem.get("/login/", HTTP_HOST="kassa.testbakkerij.nl").content.decode()
        self.assertIn('<link rel="manifest" href="/manifest.webmanifest">', html)
        self.assertIn('<meta name="theme-color"', html)

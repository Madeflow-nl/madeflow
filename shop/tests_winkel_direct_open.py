"""Winkel direct open: de webshop opent zonder dagkeuze (docs/features/verzenden-per-post.md)."""

from __future__ import annotations

from django.test import override_settings

from core.models import Tenant
from core.test_base import TwoTenantTestCase
from pages.models import Page


@override_settings(ALLOWED_HOSTS=["*"])
class WinkelDirectOpenTests(TwoTenantTestCase):
    def _zet(self, tenant: Tenant, dag_vooraf: bool) -> None:
        tenant.webshop_dag_vooraf = dag_vooraf
        tenant.save(update_fields=["webshop_dag_vooraf"])

    def test_default_stuurt_naar_landing(self) -> None:
        response = self.client.get("/assortiment/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/bestellen/start", response["Location"])

    def test_direct_open_zonder_datumbalk(self) -> None:
        self._zet(self.tenant, False)
        response = self.client.get("/assortiment/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'class="date-bar"')
        self.assertNotContains(response, "checkout-requested")

    def test_met_dag_vooraf_wel_datumbalk(self) -> None:
        response = self.client.get("/assortiment/?browse=1", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertContains(response, 'class="date-bar"')
        self.assertContains(response, "checkout-requested")

    def test_module_hosting_zonder_landing_naar_winkel(self) -> None:
        self.tenant.hosting_mode = Tenant.HOSTING_MODULE
        self.tenant.webshop_dag_vooraf = False
        self.tenant.save(update_fields=["hosting_mode", "webshop_dag_vooraf"])
        # Zonder pagina's valt / door naar de webshop-homepage (pages.views.landing).
        Page.objects.filter(tenant=self.tenant).delete()
        # Module-hosting draait op bestellen.<domein>; de domeinmap opnieuw opbouwen.
        from core.middleware import TenantRoutingMiddleware

        TenantRoutingMiddleware.invalidate_cache()
        response = self.client.get("/", HTTP_HOST=f"bestellen.{self.TENANT_DOMAIN}")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/assortiment/")

    def test_andere_tenant_houdt_landing(self) -> None:
        self._zet(self.tenant, False)
        response = self.client.get("/assortiment/", HTTP_HOST=self.OTHER_DOMAIN)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/bestellen/start", response["Location"])


@override_settings(ALLOWED_HOSTS=["*"])
class WinkelLinkMetCategorieTests(TwoTenantTestCase):
    """Een link naar een categorie of zoekopdracht opent de winkel, ook met dag vooraf."""

    def test_categorie_en_zoek_openen_de_winkel(self) -> None:
        for query in ("?categorie=brood", "?zoek=desem"):
            response = self.client.get(f"/assortiment/{query}", HTTP_HOST=self.TENANT_DOMAIN)
            self.assertEqual(response.status_code, 200, query)

    def test_lege_categorie_blijft_naar_landing(self) -> None:
        response = self.client.get("/assortiment/?categorie=", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 302)

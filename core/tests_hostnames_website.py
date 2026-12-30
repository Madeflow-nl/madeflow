"""Website op het hoofddomein van een bestelmodule-winkel.

Wat hier vastligt: alleen bij de bestelmodule, het vinkje aan én een bevestigd domein serveert
MadeFlow het hoofddomein als website (``shop.urls_website``). De winkel blijft op bestellen, en
een winkel zonder vinkje (de standaard) houdt precies dezelfde routes.
"""

from __future__ import annotations

from django.http import HttpResponse
from django.test import RequestFactory, override_settings

from core.hostnames import tenant_routes, unique_domain_map
from core.middleware import TenantRoutingMiddleware
from core.services.host_trust import _build_verified_hosts
from core.test_base import TwoTenantTestCase


@override_settings(ALLOWED_HOSTS=["*"])
class WebsiteOpHoofddomeinTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.hosting_mode = "module"
        self.tenant.website_op_hoofddomein = True
        self.tenant.save(update_fields=["hosting_mode", "website_op_hoofddomein"])
        TenantRoutingMiddleware.invalidate_cache()

    def _urlconf(self, host: str) -> tuple[int, str | None]:
        gezien: dict[str, str | None] = {}

        def view(request: object) -> HttpResponse:
            gezien["urlconf"] = getattr(request, "urlconf", None)
            return HttpResponse("OK")

        response = TenantRoutingMiddleware(view)(RequestFactory().get("/", HTTP_HOST=host))
        return response.status_code, gezien.get("urlconf")

    def test_hoofddomein_is_de_website_en_bestellen_de_winkel(self) -> None:
        domein = self.tenant.domain

        self.assertEqual(self._urlconf(domein), (200, "shop.urls_website"))
        self.assertEqual(self._urlconf(f"bestellen.{domein}"), (200, "shop.urls"))

    def test_zonder_vinkje_geen_website(self) -> None:
        self.tenant.website_op_hoofddomein = False
        self.tenant.save(update_fields=["website_op_hoofddomein"])

        hosts = [host for host, _ in tenant_routes(self.tenant)]

        self.assertNotIn(self.tenant.domain, hosts)
        self.assertIn(f"bestellen.{self.tenant.domain}", hosts)

    def test_volledige_webshop_negeert_het_vinkje(self) -> None:
        self.tenant.hosting_mode = "full"
        self.tenant.save(update_fields=["hosting_mode"])

        self.assertIn((self.tenant.domain, "shop.urls"), tenant_routes(self.tenant))
        self.assertNotIn((self.tenant.domain, "shop.urls_website"), tenant_routes(self.tenant))

    def test_onbevestigd_domein_geen_website(self) -> None:
        self.tenant.domain_verified = False
        self.tenant.save(update_fields=["domain_verified"])
        TenantRoutingMiddleware.invalidate_cache()

        self.assertEqual(self._urlconf(self.tenant.domain)[0], 404)

    def test_website_is_csrf_vertrouwd_en_botst_niet(self) -> None:
        self.assertIn(self.tenant.domain, _build_verified_hosts())
        kaart = unique_domain_map([self.tenant, self.other_tenant])
        self.assertEqual(kaart[self.tenant.domain], (self.tenant.pk, "shop.urls_website"))

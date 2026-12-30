"""Een adres dat niet bestaat: de backoffice toont zijn eigen pagina (NL-6).

De andere hosts houden hun eigen gedrag: de webshop zijn 404 met producten, de kassa en
de landing de kale serverpagina. Een onbekende host komt nooit bij een handler.
"""

from __future__ import annotations

from django.conf import settings
from django.contrib.auth.models import User
from django.test import Client, RequestFactory, override_settings
from django.urls import reverse

from bakery_backoffice.views import page_not_found
from core.hostnames import tenant_routes
from core.models import Tenant, TenantStaff
from core.test_base import TwoTenantTestCase

ONBEKEND = "/dit-adres-bestaat-niet/"
TITEL = "Pagina niet gevonden"
ZIN = "Dit adres bestaat niet of is verplaatst."


@override_settings(DEBUG=False, ALLOWED_HOSTS=["*"])
class PaginaNietGevondenTests(TwoTenantTestCase):
    def _host(self, urlconf: str) -> str:
        return next(host for host, conf in tenant_routes(self.tenant) if conf == urlconf)

    def _html(self, response: object) -> str:
        return " ".join(response.content.decode().split())  # type: ignore[attr-defined]

    def test_ingelogd_eigen_pagina_met_menu(self) -> None:
        response = self.client.get(ONBEKEND, HTTP_HOST=self._host("bakery_backoffice.urls"))

        self.assertEqual(response.status_code, 404)
        self.assertTemplateUsed(response, "auth/404.html")
        html = self._html(response)
        self.assertIn(f'<h1 class="page-title">{TITEL}</h1>', html)
        self.assertIn(ZIN, html)
        self.assertIn(f'href="{reverse("orders:list")}" class="bo-btn bo-btn-primary', html)
        self.assertIn(">Terug naar Bestellingen</a>", html)
        # Het menu blijft staan, zonder gemarkeerd onderdeel.
        self.assertIn('class="sidebar-link', html)
        self.assertNotIn('aria-current="page"', html)
        self.assertNotRegex(html, r'class="sidebar-link[^"]* active')

    def test_niet_ingelogd_geen_omleiding_en_knop_naar_inloggen(self) -> None:
        response = Client().get(ONBEKEND, HTTP_HOST=self._host("bakery_backoffice.urls"))

        self.assertEqual(response.status_code, 404)
        self.assertTemplateUsed(response, "auth/404.html")
        html = self._html(response)
        self.assertIn(f'<h1 class="page-title">{TITEL}</h1>', html)
        self.assertIn(f'href="{reverse("login")}" class="bo-btn bo-btn-primary', html)
        self.assertIn(">Naar inloggen</a>", html)
        self.assertNotIn("Terug naar Bestellingen", html)
        self.assertNotIn('class="sidebar-link', html)

    def test_pad_en_foutdetails_komen_niet_terug(self) -> None:
        pad = "/geheim-pad-9f3k/<script>alert(1)</script>/"
        for client in (self.client, Client()):
            response = client.get(pad, HTTP_HOST=self._host("bakery_backoffice.urls"))
            self.assertEqual(response.status_code, 404)
            html = response.content.decode()
            for verboden in (
                "geheim-pad-9f3k",
                "alert(1)",
                "Not Found",
                "The requested resource",
                "Traceback",
                "urlpatterns",
            ):
                with self.subTest(verboden=verboden):
                    self.assertNotIn(verboden, html)

    def test_geen_gegevens_van_de_bakkerij_voor_wie_niet_is_ingelogd(self) -> None:
        self.tenant.notification_email = "eigenaar-prive@testbakkerij.nl"
        self.tenant.save(update_fields=["notification_email"])
        response = Client().get(ONBEKEND, HTTP_HOST=self._host("bakery_backoffice.urls"))
        html = response.content.decode()
        self.assertNotIn("eigenaar-prive@testbakkerij.nl", html)
        self.assertNotIn(self.customer.name, html)
        self.assertNotIn(self.user.username, html)

    def test_menu_volgt_de_rol_en_de_bakkerij(self) -> None:
        host = self._host("bakery_backoffice.urls")
        kassa = User.objects.create_user(username="kassarol", password="testpass")  # noqa: S106
        TenantStaff.objects.create(user=kassa, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        client = Client()
        client.force_login(kassa)
        html = self._html(client.get(ONBEKEND, HTTP_HOST=host))
        self.assertIn(f'href="{reverse("orders:list")}" class="sidebar-link', html)
        self.assertNotIn(f'href="{reverse("customers:list")}"', html)
        self.assertNotIn(f'href="{reverse("core:settings")}"', html)

        # Medewerker van een andere bakkerij: ingelogd, maar hier geen menu.
        html = self._html(self.other_client.get(ONBEKEND, HTTP_HOST=host))
        self.assertIn(TITEL, html)
        self.assertNotIn('class="sidebar-link', html)

    def test_bestaand_adres_zonder_recht_blijft_403(self) -> None:
        # 403 en 404 blijven wat ze zijn: een adres dat bestaat wordt geen "niet gevonden".
        user = User.objects.create_user(username="zonderrol", password="testpass")  # noqa: S106
        client = Client()
        client.force_login(user)
        host = self._host("bakery_backoffice.urls")

        bestaand = client.get(reverse("orders:list"), HTTP_HOST=host)
        onbekend = client.get(ONBEKEND, HTTP_HOST=host)

        self.assertEqual(bestaand.status_code, 403)
        self.assertTemplateUsed(bestaand, "auth/403.html")
        self.assertEqual(onbekend.status_code, 404)
        self.assertTemplateUsed(onbekend, "auth/404.html")

    def test_uitzondering_komt_niet_in_de_pagina(self) -> None:
        request = RequestFactory().get(ONBEKEND)
        request.user = self.user
        request.tenant = self.tenant  # type: ignore[attr-defined]
        response = page_not_found(request, Exception("intern-detail-77"))
        self.assertEqual(response.status_code, 404)
        self.assertNotIn("intern-detail-77", response.content.decode())

    def test_winkel_houdt_de_webshop_404(self) -> None:
        response = Client().get(ONBEKEND, HTTP_HOST=self._host("shop.urls"))
        self.assertEqual(response.status_code, 404)
        self.assertTemplateUsed(response, "webshop/404.html")
        self.assertTemplateNotUsed(response, "auth/404.html")

    def test_kassa_houdt_de_kale_pagina(self) -> None:
        response = Client().get(ONBEKEND, HTTP_HOST=self._host("kassa.urls"))
        self.assertEqual(response.status_code, 404)
        self.assertTemplateNotUsed(response, "auth/404.html")
        self.assertNotIn(TITEL, response.content.decode())

    def test_landing_houdt_de_kale_pagina(self) -> None:
        response = Client().get(ONBEKEND, HTTP_HOST=settings.MADEFLOW_DOMAIN)
        self.assertEqual(response.status_code, 404)
        self.assertTemplateNotUsed(response, "auth/404.html")
        self.assertNotIn(TITEL, response.content.decode())

    def test_onbekende_host_komt_niet_bij_de_handler(self) -> None:
        response = Client().get(ONBEKEND, HTTP_HOST="onbekend.example.org")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.content, b"Unknown domain")


@override_settings(DEBUG=False)
class PaginaNietGevondenZonderBakkerijTests(TwoTenantTestCase):
    def test_zonder_actieve_bakkerij_geen_fout(self) -> None:
        # Host "testserver" valt terug op de eerste actieve bakkerij; is er geen, dan
        # is request.tenant None en moet de pagina nog steeds renderen.
        Tenant.objects.update(is_active=False)
        response = Client().get(ONBEKEND)
        self.assertEqual(response.status_code, 404)
        self.assertTemplateUsed(response, "auth/404.html")
        self.assertIn(TITEL, response.content.decode())

"""Zijbalk uit één menu-definitie (PLAN_BACKOFFICE_OPRUIMEN COMMIT_5, 6).

Indeling (productowner, 29 nov 2026): knop Nieuwe bestelling; Vandaag, Assortiment, Klanten & geld;
voet met Webshop openen, Kassa openen, Instellingen. Herhalingen is een tab onder Bestellingen.
Op elke pagina is hooguit één item actief.
"""

from __future__ import annotations

import re

from django.contrib.auth.models import User
from django.test import Client
from django.urls import resolve, reverse

from core.models import TenantStaff
from core.navigatie import SUBNAV, zijbalk_voor
from core.test_base import MadeFlowTestCase, WinkelvoorraadAanMixin

_LINK = re.compile(r'<a href="([^"]+)"[^>]*class="sidebar-link([^"]*)"')


class ZijbalkMenuTests(WinkelvoorraadAanMixin, MadeFlowTestCase):
    def _zijbalk(self, client: Client, url: str) -> str:
        response = client.get(url)
        self.assertEqual(response.status_code, 200)
        html = " ".join(response.content.decode().split())
        start = html.index('<aside class="sidebar"')
        return html[start : html.index("</aside>", start)]

    def _links(self, zijbalk: str) -> list[str]:
        return [href for href, _ in _LINK.findall(zijbalk)]

    def _alle_links(self, zijbalk: str) -> list[str]:
        return re.findall(r'<a href="([^"]+)"', zijbalk)

    def _actief(self, zijbalk: str) -> list[str]:
        return [href for href, klassen in _LINK.findall(zijbalk) if "active" in klassen.split()]

    def _client(self, rol: str) -> Client:
        user = User.objects.create_user(username=f"nav_{rol}", password="x")
        TenantStaff.objects.create(user=user, tenant=self.tenant, role=rol)
        client = Client()
        client.force_login(user)
        return client

    def test_items_per_rol(self) -> None:
        intern = {
            TenantStaff.ROLE_CASHIER: [
                "/orders/create/",
                "/orders/",
                "/production/winkelvoorraad/",
            ],
            # Rapportage is voor de eigenaar, net als de pagina zelf (COMMIT_10).
            TenantStaff.ROLE_EMPLOYEE: [
                "/orders/create/",
                "/orders/",
                "/production/winkelvoorraad/",
                "/customers/",
            ],
            TenantStaff.ROLE_BAKER: [
                "/orders/create/",
                "/orders/",
                "/production/",
                "/production/winkelvoorraad/",
                "/products/",
                "/recipes/",
                "/recipes/ingredienten/",
                "/leveringen/wachtrij/",
                "/customers/",
            ],
        }
        for rol, verwacht in intern.items():
            with self.subTest(rol=rol):
                zijbalk = self._zijbalk(self._client(rol), reverse("production:winkelvoorraad"))
                links = [h for h in self._alle_links(zijbalk) if h.startswith("/")]
                self.assertEqual(links, verwacht)

    def test_groepen_in_volgorde(self) -> None:
        zijbalk = self._zijbalk(self.client, reverse("orders:list"))
        labels = re.findall(r'<div class="sidebar-section-label">([^<]+)</div>', zijbalk)
        self.assertEqual(
            [lab.strip() for lab in labels], ["Vandaag", "Assortiment", "Klanten &amp; geld"]
        )
        self.assertNotIn(">Klanten</div>", zijbalk)

    def test_herhalingen_niet_in_de_zijbalk_wel_bereikbaar(self) -> None:
        zijbalk = self._zijbalk(self.client, reverse("recurring-overview"))
        self.assertNotIn('href="/herhalingen/"', zijbalk)
        self.assertEqual(self._actief(zijbalk), ["/orders/"])

    def test_voet_onderaan(self) -> None:
        zijbalk = self._zijbalk(self.client, reverse("orders:list"))
        voet = zijbalk[zijbalk.index('class="sidebar-voet"') :]
        for href in (self.tenant.get_shop_url(), self.tenant.get_kassa_url(), "/settings/"):
            with self.subTest(href=href):
                self.assertIn(f'href="{href}"', voet)

    def test_eigenaar_ziet_alle_bestemmingen_behalve_herhalingen(self) -> None:
        zijbalk = self._zijbalk(self.client, reverse("orders:list"))
        links = self._alle_links(zijbalk)
        self.assertEqual(len(links), 14)
        self.assertIn("/settings/", links)
        self.assertIn("/orders/facturen/", links)
        self.assertIn(self.tenant.get_shop_url(), links)
        self.assertIn(self.tenant.get_kassa_url(), links)

    def test_externe_links_openen_een_nieuw_tabblad(self) -> None:
        zijbalk = self._zijbalk(self.client, reverse("orders:list"))
        for url in (self.tenant.get_shop_url(), self.tenant.get_kassa_url()):
            with self.subTest(url=url):
                blok = zijbalk[zijbalk.index(f'href="{url}"') :]
                self.assertIn('target="_blank"', blok[: blok.index(">")])

    def test_precies_een_item_actief(self) -> None:
        gevallen = {
            reverse("orders:list"): "/orders/",
            reverse("orders:reports"): "/orders/rapportage/",
            reverse("orders:invoice_list"): "/orders/facturen/",
            reverse("production:winkelvoorraad"): "/production/winkelvoorraad/",
            reverse("recipes:ingredient_list"): "/recipes/ingredienten/",
            reverse("customers:list"): "/customers/",
            reverse("core:settings_tab", kwargs={"tab": "bedrijf"}): "/settings/",
        }
        for url, actief in gevallen.items():
            with self.subTest(url=url):
                self.assertEqual(self._actief(self._zijbalk(self.client, url)), [actief])

    def _actief_op(self, pad: str, staff_level: int = 40) -> list[str]:
        zijbalk = zijbalk_voor(staff_level, resolve(pad), self.tenant)
        items = [i for g in zijbalk.groepen for i in g.items] + list(zijbalk.voet)
        if zijbalk.knop:
            items.append(zijbalk.knop)
        return [i.href for i in items if i.actief]

    def test_markering_per_onderdeel(self) -> None:
        # Per adres het ene onderdeel dat gemarkeerd is (NL-10). Leeg = bewust geen.
        gevallen = {
            reverse("orders:list"): ["/orders/"],
            reverse("orders:detail", args=[1]): ["/orders/"],
            reverse("orders:print_preview", args=[1]): ["/orders/"],
            reverse("orders:mislukte_pogingen"): ["/orders/"],
            reverse("orders:pin_niet_bevestigd"): ["/orders/"],
            reverse("recurring-overview"): ["/orders/"],
            reverse("orders:create"): ["/orders/create/"],
            reverse("orders:dashboard"): [],
            reverse("orders:invoice_list"): ["/orders/facturen/"],
            reverse("orders:invoice_detail", args=[1]): ["/orders/facturen/"],
            reverse("orders:reports"): ["/orders/rapportage/"],
            reverse("orders:reports_integrity"): ["/orders/rapportage/"],
            reverse("orders:payout_uitbetalingen"): ["/orders/rapportage/"],
            reverse("orders:boekhouding_controle"): ["/orders/rapportage/"],
            reverse("orders:accounting_home_list"): ["/orders/rapportage/"],
            reverse("production:matrix"): ["/production/"],
            reverse("production:winkelvoorraad"): ["/production/winkelvoorraad/"],
            reverse("products:list"): ["/products/"],
            reverse("recipes:recipe_list"): ["/recipes/"],
            reverse("recipes:ingredient_list"): ["/recipes/ingredienten/"],
            reverse("sourcing:pakbon_wachtrij_page"): ["/leveringen/wachtrij/"],
            reverse("customers:list"): ["/customers/"],
            reverse("core:settings"): ["/settings/"],
            reverse("core:settings_tab", kwargs={"tab": "bedrijf"}): ["/settings/"],
            # De boekhoudwizard hoort bij Instellingen, niet bij Bestellingen.
            reverse("orders:setup_wizard"): ["/settings/"],
            reverse("orders:setup_wizard_checklist"): ["/settings/"],
        }
        for pad, verwacht in gevallen.items():
            with self.subTest(pad=pad):
                self.assertEqual(self._actief_op(pad), verwacht)

    def test_elk_tabblad_markeert_zijn_eigen_onderdeel(self) -> None:
        # Een nieuw tabblad onder Bestellingen of Rapportage moet ook in het menu kloppen.
        onderdeel = {"bestellingen": "/orders/", "rapportage": "/orders/rapportage/"}
        for naam, href in onderdeel.items():
            for tab in SUBNAV[naam]:
                with self.subTest(tab=tab.url_name):
                    self.assertEqual(self._actief_op(reverse(tab.url_name)), [href])

    def test_markering_geeft_geen_onderdeel_dat_de_rol_niet_ziet(self) -> None:
        # Een bakker (30) ziet Facturen en Rapportage niet, ook niet op die adressen.
        for pad in (
            reverse("orders:invoice_detail", args=[1]),
            reverse("orders:reports_integrity"),
            reverse("orders:payout_uitbetalingen"),
        ):
            with self.subTest(pad=pad):
                zijbalk = zijbalk_voor(30, resolve(pad), self.tenant)
                hrefs = [i.href for g in zijbalk.groepen for i in g.items]
                self.assertNotIn("/orders/facturen/", hrefs)
                self.assertNotIn("/orders/rapportage/", hrefs)
                self.assertEqual(self._actief_op(pad, staff_level=30), [])

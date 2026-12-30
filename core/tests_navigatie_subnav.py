"""Tabbalk met subpagina's onder de paginakop (PLAN_BACKOFFICE_OPRUIMEN COMMIT_7)."""

from __future__ import annotations

from django.template import Context, Template
from django.test import RequestFactory
from django.urls import resolve, reverse

from core.navigatie import SUBNAV, subnav_voor
from core.test_base import MadeFlowTestCase


class SubnavTests(MadeFlowTestCase):
    def _match(self, url_name: str):  # type: ignore[no-untyped-def]
        return resolve(reverse(url_name))

    def test_actieve_tab_volgt_de_pagina(self) -> None:
        tabs = subnav_voor("bestellingen", 40, self._match("orders:mislukte_pogingen"), self.tenant)
        self.assertEqual([t.actief for t in tabs], [False, False, True, False])

    def test_tabs_volgen_het_rolniveau(self) -> None:
        tabs = subnav_voor("bestellingen", 20, self._match("orders:list"), self.tenant)
        self.assertEqual(len(tabs), 3)  # zonder Pin niet bevestigd (eigenaar)
        self.assertEqual(
            subnav_voor("bestellingen", 10, self._match("orders:list"), self.tenant), ()
        )

    def test_tab_post_alleen_als_de_bakkerij_per_post_verstuurt(self) -> None:
        from decimal import Decimal

        from django.utils import timezone

        from orders.models import Order

        labels = [str(t.label) for t in subnav_voor("bestellingen", 40, None, self.tenant)]
        self.assertNotIn("Per post", labels)
        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            fulfilment_type="delivery",
            delivery_date=timezone.localdate(),
            shipping_method="pakket",
            total=Decimal("12.50"),
        )
        tabs = subnav_voor("bestellingen", 40, self._match("orders:post"), self.tenant)
        post = next(t for t in tabs if str(t.label) == "Per post")
        self.assertTrue(post.actief)
        self.assertEqual(post.badge, "sidebar_post_te_doen")
        self.assertFalse(next(t for t in tabs if str(t.label) == "Overzicht").actief)

    def test_module_tabs_alleen_met_module_aan(self) -> None:
        self.tenant.organic_admin_enabled = False
        tabs = subnav_voor(
            "leveringen", 40, self._match("sourcing:pakbon_wachtrij_page"), self.tenant
        )
        self.assertEqual(len(tabs), 2)
        self.tenant.organic_admin_enabled = True
        tabs = subnav_voor(
            "leveringen", 40, self._match("sourcing:pakbon_wachtrij_page"), self.tenant
        )
        self.assertEqual(len(tabs), 4)

    def test_elke_tab_wijst_naar_een_bestaande_pagina(self) -> None:
        for onderdeel, tabs in SUBNAV.items():
            for tab in tabs:
                with self.subTest(onderdeel=onderdeel, tab=tab.url_name):
                    reverse(tab.url_name)

    def test_template_tag_rendert_tabbalk_met_actieve_tab(self) -> None:
        request = RequestFactory().get(reverse("orders:list"))
        request.resolver_match = resolve(reverse("orders:list"))
        html = Template('{% load navigatie_tags %}{% subnav "bestellingen" %}').render(
            Context(
                {
                    "request": request,
                    "staff_level": 40,
                    "tenant": self.tenant,
                    "sidebar_pin_unconfirmed": 2,
                }
            )
        )
        self.assertIn('class="tab-bar subnav"', html)
        self.assertIn('class="tab is-active"', html)
        self.assertIn('aria-current="page"', html)
        self.assertIn('<span class="tab-count">2</span>', html)


class BestellingenTabsTests(MadeFlowTestCase):
    """De vier pagina's onder Bestellingen tonen dezelfde tabbalk (COMMIT_8)."""

    PAGINAS = (
        "orders:list",
        "recurring-overview",
        "orders:mislukte_pogingen",
        "orders:pin_niet_bevestigd",
    )

    def _html(self, url_name: str) -> str:
        response = self.client.get(reverse(url_name))
        self.assertEqual(response.status_code, 200)
        return " ".join(response.content.decode().split())

    def test_zelfde_tabbalk_met_eigen_actieve_tab(self) -> None:
        for url_name in self.PAGINAS:
            with self.subTest(pagina=url_name):
                html = self._html(url_name)
                balk = html[html.index('class="tab-bar subnav"') :]
                balk = balk[: balk.index("</nav>")]
                for andere in self.PAGINAS:
                    self.assertIn(f'href="{reverse(andere)}"', balk)
                actief = balk[: balk.index('aria-current="page"')]
                self.assertIn(f'href="{reverse(url_name)}"', actief[actief.rindex("<a ") :])

    def test_geen_kruimelpad_op_deze_hoofdpaginas(self) -> None:
        for url_name in self.PAGINAS:
            with self.subTest(pagina=url_name):
                self.assertNotIn('class="breadcrumbs"', self._html(url_name))

    def test_nieuwe_bestelling_blijft_een_knop(self) -> None:
        html = self._html("orders:list")
        kop = html[html.index('class="page-header-actions"') :]
        self.assertIn('href="/orders/create/"', kop[: kop.index('class="tab-bar subnav"')])


class LeveringenEnProductieTests(MadeFlowTestCase):
    """Leveringen met tabs, Productie met knoppen in plaats van tekstlinks (COMMIT_9)."""

    PAGINAS = (
        "sourcing:pakbon_wachtrij_page",
        "sourcing:pakbon_leveringen_page",
        "sourcing:massabalans_page",
        "sourcing:trace_page",
    )

    def _html(self, url_name: str) -> str:
        response = self.client.get(reverse(url_name))
        self.assertEqual(response.status_code, 200)
        return " ".join(response.content.decode().split())

    def test_leveringen_tabs_met_bio_module(self) -> None:
        self.tenant.organic_admin_enabled = True
        self.tenant.save()
        for url_name in self.PAGINAS:
            with self.subTest(pagina=url_name):
                html = self._html(url_name)
                balk = html[html.index('class="tab-bar subnav"') :]
                balk = balk[: balk.index("</nav>")]
                for andere in self.PAGINAS:
                    self.assertIn(f'href="{reverse(andere)}"', balk)
                self.assertIn('<h1 class="page-title">', html)

    def test_leveringen_zonder_bio_module_twee_tabs(self) -> None:
        self.tenant.organic_admin_enabled = False
        self.tenant.save()
        html = self._html("sourcing:pakbon_wachtrij_page")
        self.assertIn('class="tab-bar subnav"', html)
        self.assertNotIn(f'href="{reverse("sourcing:massabalans_page")}"', html)

    def test_productie_zonder_dashboard_kruimelpad(self) -> None:
        html = self._html("production:matrix")
        self.assertNotIn(">Dashboard<", html)
        self.assertNotIn('class="breadcrumbs"', html)


class RapportageTabsTests(MadeFlowTestCase):
    """Rapportage met tabs; Exporteer blijft een knop in de kop (COMMIT_10)."""

    PAGINAS = (
        "orders:reports",
        "orders:reports_integrity",
        "orders:payout_uitbetalingen",
        "orders:boekhouding_controle",
        "orders:accounting_home_list",
    )

    def test_zelfde_tabbalk_op_alle_vijf(self) -> None:
        for url_name in self.PAGINAS:
            with self.subTest(pagina=url_name):
                response = self.client.get(reverse(url_name))
                self.assertEqual(response.status_code, 200)
                html = " ".join(response.content.decode().split())
                balk = html[html.index('class="tab-bar subnav"') :]
                balk = balk[: balk.index("</nav>")]
                for andere in self.PAGINAS:
                    self.assertIn(f'href="{reverse(andere)}"', balk)
                self.assertNotIn('class="breadcrumbs"', html)

    def test_exporteer_staat_in_de_kop_niet_tussen_de_tabs(self) -> None:
        html = " ".join(self.client.get(reverse("orders:reports")).content.decode().split())
        kop = html[html.index('class="page-header"') : html.index('class="tab-bar subnav"')]
        self.assertIn("Exporteer", kop)

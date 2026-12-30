"""Tests voor het basis-template van het website-thema.

Het thema staat naast webshop/base.html en niet erin, want die basis wordt
door assortiment, winkelwagen en afrekenen gedeeld. Deze tests bewaken de twee
dingen die stil kunnen breken: de header en footer moeten renderen met wat de
tenant heeft ingevuld, en er mag geen kleur in de HTML sluipen.
"""

from __future__ import annotations

import re

from django.contrib.auth.models import AnonymousUser
from django.template.loader import render_to_string
from django.test import RequestFactory, override_settings

from branding.models import BrandKit
from core.test_base import MadeFlowTestCase

KLEUR_PATROON = re.compile(r"#[0-9a-fA-F]{3,8}\b|rgba?\(\s*\d")


@override_settings(ROOT_URLCONF="shop.urls")
class ThemaBaseRenderTest(MadeFlowTestCase):
    """De basis rendert met de gegevens van de tenant."""

    def setUp(self) -> None:
        super().setUp()
        self.brandkit = BrandKit.load(self.tenant)
        self.request = RequestFactory().get("/")
        self.request.tenant = self.tenant  # type: ignore[attr-defined]
        self.request.user = AnonymousUser()

    def _render(self, **context: object) -> str:
        basis = {
            "tenant": self.tenant,
            "tenant_name": self.tenant.name,
            "nav_pages": [],
            "request": self.request,
        }
        basis.update(context)
        return render_to_string("webshop/thema/base.html", basis, request=self.request)

    def test_de_naam_van_de_bakkerij_staat_in_de_kop(self) -> None:
        html = self._render()

        self.assertIn(self.tenant.name, html)

    def test_beide_stylesheets_worden_geladen_in_de_juiste_volgorde(self) -> None:
        """Eerst de tokens, dan de opmaak: andersom staat de opmaak op niets."""
        html = self._render()

        tokens_positie = html.index("branding/thema.css")
        opmaak_positie = html.index("css/webshop/thema.css")
        self.assertLess(tokens_positie, opmaak_positie)

    def test_geen_kleur_in_de_html(self) -> None:
        """Alle kleur hoort uit de tokens te komen, niet uit het template."""
        html = self._render()
        binnen_style_of_svg = re.sub(r"<svg.*?</svg>", "", html, flags=re.S)

        self.assertIsNone(KLEUR_PATROON.search(binnen_style_of_svg))

    def test_zonder_ingevulde_gegevens_valt_het_niet_om(self) -> None:
        """Een verse tenant heeft geen adres, telefoon of tagline."""
        self.tenant.company_address = ""
        self.tenant.company_phone = ""
        self.tenant.notification_email = ""
        self.tenant.save()
        self.brandkit.tagline = ""
        self.brandkit.save()

        html = self._render()

        self.assertIn("site-footer", html)
        self.assertNotIn("Contact</h2>", html)


@override_settings(ROOT_URLCONF="shop.urls")
class ThemaNavigatieTest(MadeFlowTestCase):
    """De navigatie komt uit de Page-records van de tenant."""

    def setUp(self) -> None:
        super().setUp()
        self.request = RequestFactory().get("/")
        self.request.tenant = self.tenant  # type: ignore[attr-defined]
        self.request.user = AnonymousUser()

    def _render(self, nav_pages: list[dict[str, object]], huidige_slug: str = "") -> str:
        return render_to_string(
            "webshop/thema/_header.html",
            {
                "tenant": self.tenant,
                "tenant_name": self.tenant.name,
                "nav_pages": nav_pages,
                "huidige_slug": huidige_slug,
                "request": self.request,
            },
            request=self.request,
        )

    def test_paginas_van_de_tenant_staan_in_het_menu(self) -> None:
        html = self._render(
            [
                {"title": "Bakkerij", "slug": "bakkerij", "page_type": "content"},
                {"title": "Agenda", "slug": "agenda", "page_type": "content"},
            ]
        )

        self.assertIn('href="/bakkerij/"', html)
        self.assertIn("Agenda", html)

    def test_de_huidige_pagina_is_gemarkeerd(self) -> None:
        html = self._render(
            [{"title": "Agenda", "slug": "agenda", "page_type": "content"}],
            huidige_slug="agenda",
        )

        self.assertIn('aria-current="page"', html)

    def test_zonder_paginas_valt_het_menu_terug_op_het_assortiment(self) -> None:
        html = self._render([])

        self.assertIn("Assortiment", html)

    def test_uitgelogd_staat_er_een_inlogknop(self) -> None:
        html = self._render([])

        self.assertIn("Inloggen", html)
        self.assertNotIn("Uitloggen", html)

    def test_ingelogd_staat_de_voornaam_er_met_een_uitlogknop(self) -> None:
        self.user.first_name = "Sanne"
        self.user.save()
        self.request.user = self.user

        html = self._render([])

        self.assertIn("Sanne", html)
        self.assertIn("Uitloggen", html)


@override_settings(ROOT_URLCONF="shop.urls")
class ThemaBodyKlasseTest(MadeFlowTestCase):
    """De paginaklasse staat los van thema/thema--winkel (zonder spatie viel thema-home erop vast)."""

    def test_homepage_klasse_is_een_eigen_woord(self) -> None:
        request = RequestFactory().get("/")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        request.user = AnonymousUser()
        for weergave, verwacht in (
            ("", ["thema", "thema-home"]),
            ("rijen", ["thema", "thema--winkel", "thema-home"]),
        ):
            with self.subTest(weergave=weergave):
                self.tenant.winkel_weergave = weergave
                html = render_to_string(
                    "webshop/thema/homepage.html",
                    {
                        "tenant": self.tenant,
                        "tenant_name": self.tenant.name,
                        "nav_pages": [],
                        "request": request,
                    },
                    request=request,
                )
                klasse = re.search(r'<body class="([^"]*)"', html)
                assert klasse is not None
                self.assertEqual(klasse.group(1).split(), verwacht)

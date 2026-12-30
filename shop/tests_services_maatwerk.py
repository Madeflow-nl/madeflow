"""Tests voor maatwerk in de bestelmodule (shop/services/maatwerk.py, maatwerk_tags).

Vast ligt: zonder maatwerk verandert er niets; maatwerk van A komt nooit bij B; een slug met
vreemde tekens doet niet mee; een kapot maatwerkblok breekt de winkel nooit (de gewone voet
komt terug); de kop met inloggen en mandje blijft altijd van MadeFlow.
"""

from __future__ import annotations

import copy
import io
import tempfile
from pathlib import Path
from typing import Any

from django.conf import settings
from django.contrib.staticfiles import finders
from django.test import RequestFactory, override_settings
from django.urls import NoReverseMatch

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from shop.context_processors import maatwerk as maatwerk_context
from shop.services import maatwerk as dienst
from shop.services.maatwerk import GEEN, blok_sjabloon, maatwerk_voor

SHOP_DOMAIN = "testbakkerij.nl"


class _MetMaatwerkMap(MadeFlowTestCase):
    """Een tijdelijke privé-map, zoals ``madeflow-maatwerk`` op de server."""

    def setUp(self) -> None:
        super().setUp()
        self._tmp = tempfile.TemporaryDirectory()
        self.map = Path(self._tmp.name)
        templates: list[dict[str, Any]] = copy.deepcopy(settings.TEMPLATES)
        templates[0]["DIRS"] = [*templates[0]["DIRS"], self.map / "templates"]
        self._instellingen = override_settings(
            TEMPLATES=templates,
            STATICFILES_DIRS=[*settings.STATICFILES_DIRS, self.map / "static"],
            ALLOWED_HOSTS=["*"],
        )
        self._instellingen.enable()
        finders.get_finder.cache_clear()  # type: ignore[attr-defined]
        dienst._zoek_bewaard.cache_clear()

    def tearDown(self) -> None:
        self._instellingen.disable()
        finders.get_finder.cache_clear()  # type: ignore[attr-defined]
        dienst._zoek_bewaard.cache_clear()
        self._tmp.cleanup()
        super().tearDown()

    def schrijf(self, pad: str, inhoud: str) -> None:
        bestand = self.map / pad
        bestand.parent.mkdir(parents=True, exist_ok=True)
        bestand.write_text(inhoud)


class MaatwerkVoorTest(_MetMaatwerkMap):
    def test_blok_sjabloon_pad(self) -> None:
        self.assertEqual(blok_sjabloon("zaaikamer", "voet"), "maatwerk/zaaikamer/_voet.html")

    def test_zonder_maatwerk_geen(self) -> None:
        self.assertEqual(maatwerk_voor(self.tenant), GEEN)
        self.assertFalse(GEEN.actief)

    def test_stijl_en_blokken_worden_gevonden(self) -> None:
        slug = self.tenant.slug
        self.schrijf(f"static/maatwerk/{slug}/stijl.css", "body{}")
        self.schrijf(f"templates/maatwerk/{slug}/_voet.html", "voet")

        mw = maatwerk_voor(self.tenant)

        self.assertEqual(mw.css, f"maatwerk/{slug}/stijl.css")
        self.assertEqual(mw.blokken, frozenset({"voet"}))
        self.assertTrue(mw.actief)

    def test_maatwerk_van_a_komt_nooit_bij_b(self) -> None:
        a = Tenant.objects.create(name="A", slug="bakkerij-a")
        b = Tenant.objects.create(name="B", slug="bakkerij-b")
        self.schrijf("static/maatwerk/bakkerij-a/stijl.css", "body{}")

        self.assertTrue(maatwerk_voor(a).actief)
        self.assertEqual(maatwerk_voor(b), GEEN)

    def test_vreemde_slug_doet_niet_mee(self) -> None:
        self.schrijf("static/maatwerk/stijl.css", "body{}")
        self.tenant.slug = "../maatwerk"

        self.assertEqual(maatwerk_voor(self.tenant), GEEN)

    def test_blok_met_syntaxfout_valt_weg(self) -> None:
        self.schrijf(f"templates/maatwerk/{self.tenant.slug}/_voet.html", "{% if %}")

        with self.assertLogs("shop.services.maatwerk", level="ERROR"):
            self.assertEqual(maatwerk_voor(self.tenant), GEEN)

    def test_buiten_de_webshop_geen_maatwerk(self) -> None:
        self.schrijf(f"static/maatwerk/{self.tenant.slug}/stijl.css", "body{}")
        verzoek = RequestFactory().get("/")
        verzoek.tenant = self.tenant  # type: ignore[attr-defined]
        verzoek.urlconf = "bakery_backoffice.urls"  # type: ignore[attr-defined]

        self.assertEqual(maatwerk_context(verzoek), {"maatwerk": GEEN})


class MaatwerkInDeWinkelTest(_MetMaatwerkMap):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = SHOP_DOMAIN
        self.tenant.save(update_fields=["domain"])

    def haal(self, pad: str = "/bestellen/start/") -> str:
        response = self.client.get(pad, HTTP_HOST=SHOP_DOMAIN)
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_zonder_maatwerk_de_gewone_winkel(self) -> None:
        html = self.haal()

        self.assertNotIn("maatwerk-", html)
        self.assertIn('class="footer"', html)

    def test_stijl_kop_en_voet_in_de_bestelmodule(self) -> None:
        slug = self.tenant.slug
        self.schrijf(f"static/maatwerk/{slug}/stijl.css", "body{}")
        self.schrijf(
            f"templates/maatwerk/{slug}/_kop.html", '<div id="mw-kop">{{ site.maker.naam }}</div>'
        )
        self.schrijf(f"templates/maatwerk/{slug}/_voet.html", '<footer id="mw-voet"></footer>')

        html = self.haal()

        self.assertIn(f"maatwerk/{slug}/stijl.css", html)
        self.assertIn(f'class="maatwerk maatwerk-{slug}"', html)
        self.assertIn(f'<div id="mw-kop">{self.tenant.name}</div>', html)
        self.assertIn('id="mw-voet"', html)
        self.assertNotIn('class="footer"', html)
        # De kop van MadeFlow (inloggen, mandje) blijft altijd staan.
        self.assertIn('class="header', html)

    def test_kapotte_voet_breekt_de_winkel_niet(self) -> None:
        self.schrijf(
            f"templates/maatwerk/{self.tenant.slug}/_voet.html", "{% url 'bestaat-niet' %}"
        )

        with self.assertLogs("shop.templatetags.maatwerk_tags", level="ERROR"):
            html = self.haal()

        self.assertIn('class="footer"', html)

    def test_kapotte_voet_lokaal_wel_zichtbaar(self) -> None:
        self.schrijf(
            f"templates/maatwerk/{self.tenant.slug}/_voet.html", "{% url 'bestaat-niet' %}"
        )

        with override_settings(DEBUG=True), self.assertRaises(NoReverseMatch):
            self.haal()


class CheckMaatwerkTest(_MetMaatwerkMap):
    def draai(self) -> None:
        from django.core.management import call_command

        with override_settings(MAATWERK_DIR=self.map):
            call_command("check_maatwerk", stdout=io.StringIO(), stderr=io.StringIO())

    def test_goed_maatwerk(self) -> None:
        voet = "{% load herroepen %}" + " ".join(
            f"{{% url '{n}' %}}" for n in ("shop-privacy", "shop-terms", "shop-cookies")
        )
        voet += "{% toon_herroepen_link as t %}"
        self.schrijf(f"templates/maatwerk/{self.tenant.slug}/_voet.html", voet)

        self.draai()

    def test_voet_zonder_juridische_links_stopt_de_deploy(self) -> None:
        from django.core.management.base import CommandError

        self.schrijf(f"templates/maatwerk/{self.tenant.slug}/_voet.html", "<footer></footer>")

        with self.assertRaises(CommandError):
            self.draai()

    def test_syntaxfout_stopt_de_deploy(self) -> None:
        from django.core.management.base import CommandError

        self.schrijf(f"templates/maatwerk/{self.tenant.slug}/homepage.html", "{% if %}")

        with self.assertRaises(CommandError):
            self.draai()


class MaatwerkVoordeurTest(_MetMaatwerkMap):
    """Met menupagina's maar zonder startpagina blijft de eigen voorpagina de voordeur."""

    def setUp(self) -> None:
        super().setUp()
        from pages.models import Page

        self.tenant.domain = SHOP_DOMAIN
        self.tenant.website_theme_enabled = True
        self.tenant.save(update_fields=["domain", "website_theme_enabled"])
        # De testbakkerij heeft standaard een startpagina; hier gaat het om menupagina's zonder.
        Page.objects.filter(tenant=self.tenant).update(is_landing=False)
        self.menu = Page.objects.create(
            tenant=self.tenant, title="Contact", slug="contact", show_in_nav=True
        )

    def test_maatwerk_voorpagina_ondanks_menupaginas(self) -> None:
        self.schrijf(
            f"templates/maatwerk/{self.tenant.slug}/homepage.html",
            '{% extends "webshop/thema/base.html" %}{% block content %}<i id="mw-voor">ja</i>{% endblock %}',
        )

        response = self.client.get("/", HTTP_HOST=SHOP_DOMAIN)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '<i id="mw-voor">ja</i>')

    def test_zonder_maatwerk_nog_steeds_naar_de_winkel(self) -> None:
        response = self.client.get("/", HTTP_HOST=SHOP_DOMAIN)

        self.assertEqual(response.status_code, 302)

    def test_een_gekozen_startpagina_gaat_voor(self) -> None:
        self.schrijf(
            f"templates/maatwerk/{self.tenant.slug}/homepage.html",
            '{% extends "webshop/thema/base.html" %}{% block content %}<i id="mw-voor">ja</i>{% endblock %}',
        )
        self.menu.is_landing = True
        self.menu.save()

        response = self.client.get("/", HTTP_HOST=SHOP_DOMAIN)

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'id="mw-voor"')

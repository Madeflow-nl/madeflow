"""Kennispagina's als pagina (docs/features/winkelpaginas.md, "Kennispagina's").

Wat hier vastligt: render, markup (Article, Dataset), een oogstjaar zonder analyses met nette
tekst en noindex, 404 met het vinkje uit of bij een andere bakkerij, de links vanaf de
productpagina en de sitemap.
"""

from __future__ import annotations

import json
import re
from typing import Any

from core.models import Tenant
from products.services.kennis import zet_kenmerken
from shop.tests_services_kennispagina import KennispaginaBasis
from shop.tests_winkelpagina import HOST

BLOEMTYPEN = "/winkel/kennis/bloemtypen/"
OOGST = "/winkel/kennis/oogst-2026/"
WATER = "/winkel/kennis/watertemperatuur/"


def _jsonld(html: str) -> dict[str, Any]:
    blok = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
    assert blok is not None
    data: dict[str, Any] = json.loads(blok.group(1))
    return data


class KennisPaginaTests(KennispaginaBasis):
    def test_bloemtypen_pagina_en_markup(self) -> None:
        resp = self._get(BLOEMTYPEN)
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn("Bloemtypen vergeleken: T55, Type 550, tipo 0", html)
        self.assertIn(f'href="/winkel/{self.lennox.slug}/"', html)
        self.assertIn('id="t65"', html)
        artikel = _jsonld(html)["@graph"][0]
        self.assertEqual(artikel["@type"], "Article")
        termen = artikel["about"]["hasDefinedTerm"]
        self.assertIn("Type 550 (Duitsland)", termen[1]["alternateName"])
        self.assertEqual(
            artikel["mentions"][0]["url"], f"https://{HOST}/winkel/{self.lennox.slug}/"
        )

    def test_oogst_pagina_dataset(self) -> None:
        self._analyse()
        html = self._get(OOGST).content.decode()
        self.assertIn("Oogst 2026, gemeten", html)
        self.assertIn("Hiervan maken wij", html)
        self.assertIn("Wat de getallen betekenen", html)
        self.assertNotIn('name="robots"', html)
        data = _jsonld(html)["@graph"][0]
        self.assertEqual(data["@type"], "Dataset")
        self.assertEqual(data["temporalCoverage"], "2026")
        self.assertEqual([v["name"] for v in data["variableMeasured"]], ["Eiwit", "Valgetal"])
        self.assertTrue(data["variableMeasured"][0]["description"])
        self.assertEqual(data["measurementTechnique"], ["SPNA"])
        self.assertGreaterEqual(len(data["description"]), 50)

    def test_oogst_zonder_metingen_nette_tekst_en_noindex(self) -> None:
        resp = self._get(OOGST)
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn("Voor oogst 2026 hebben we nog geen metingen gepubliceerd.", html)
        self.assertIn('<meta name="robots" content="noindex, nofollow">', html)
        self.assertNotIn("application/ld+json", html)

    def test_vinkje_uit_en_andere_bakkerij(self) -> None:
        Tenant.objects.create(name="Ander", slug="ander", domain="ander.test", domain_verified=True)
        self.assertEqual(self.client.get(BLOEMTYPEN, HTTP_HOST="ander.test").status_code, 404)
        self.tenant.winkelpaginas_aan = False
        self.tenant.save()
        self.assertEqual(self._get(BLOEMTYPEN).status_code, 404)
        self.assertEqual(self._get(OOGST).status_code, 404)

    def test_productpagina_linkt_naar_beide(self) -> None:
        self._analyse()
        html = self._get().content.decode()
        self.assertIn(f'href="{BLOEMTYPEN}"', html)
        self.assertIn(f'href="{OOGST}"', html)

    def test_in_de_sitemap(self) -> None:
        self._analyse()
        xml = self._get("/winkel/sitemap.xml").content.decode()
        self.assertIn(f"<loc>https://{HOST}{BLOEMTYPEN}</loc>", xml)
        self.assertIn(f"<loc>https://{HOST}{OOGST}</loc>", xml)


class RekenhulpPaginaTests(KennispaginaBasis):
    def test_rekent_zonder_javascript(self) -> None:
        html = self._get(WATER, meel="13", ruimte="20").content.decode()
        self.assertIn('<span class="rh__getal">37 °C</span>', html)
        self.assertIn("Zo komt je deeg uit op <strong>24 °C</strong>", html)
        self.assertNotIn("rh__tegel--leeg", html)
        self.assertIn("water = 3 × deegtemperatuur − meel − keuken − wrijving", html)

    def test_lege_staat_en_melding(self) -> None:
        self.assertIn("Vul de temperatuur van je meel in.", self._get(WATER).content.decode())
        html = self._get(WATER, meel="5", ruimte="10").content.decode()
        self.assertIn("help je je desem om zeep", html)

    def test_markup_en_vinkje(self) -> None:
        graaf = _jsonld(self._get(WATER).content.decode())["@graph"]
        self.assertEqual([g["@type"] for g in graaf], ["WebApplication", "HowTo", "BreadcrumbList"])
        self.assertTrue(graaf[0]["isAccessibleForFree"])
        self.assertEqual(len(graaf[1]["step"]), 5)
        self.tenant.winkelpaginas_aan = False
        self.tenant.save()
        self.assertEqual(self._get(WATER).status_code, 404)

    def test_in_sitemap_en_gelinkt_vanaf_meel(self) -> None:
        xml = self._get("/winkel/sitemap.xml").content.decode()
        self.assertIn(f"<loc>https://{HOST}{WATER}</loc>", xml)
        self.assertIn(f'href="{WATER}"', self._get().content.decode())
        self.assertIn(f'href="{WATER}"', self._get(BLOEMTYPEN).content.decode())


class BloemkiezerPaginaTests(KennispaginaBasis):
    def setUp(self) -> None:
        super().setUp()
        zet_kenmerken(
            self.lennox,
            [{"sleutel": "Type", "waarde": "T55"}, {"sleutel": "Graan", "waarde": "Tarwe"}],
        )

    def test_overzicht_en_keuze(self) -> None:
        html = self._get("/winkel/bloemkiezer/").content.decode()
        self.assertIn("Welke bloem heb je nodig?", html)
        self.assertIn('href="/winkel/bloemkiezer/pizza/"', html)
        self.assertEqual(_jsonld(html)["@graph"][0]["@type"], "ItemList")
        html = self._get("/winkel/bloemkiezer/pizza/").content.decode()
        self.assertIn("Welke bloem voor pizza?</h1>", html)
        self.assertIn(f'href="/winkel/{self.lennox.slug}/"', html)
        artikel = _jsonld(html)["@graph"][0]
        self.assertEqual(artikel["headline"], "Welke bloem voor pizza?")
        self.assertEqual(len(artikel["mentions"]), 1)

    def test_in_het_webshopjasje_de_opmaak_van_het_assortiment(self) -> None:
        """Op het bestel-domein: zoekbalk, kruimel en het lichte paneel (9 nov 2026)."""
        self.tenant.winkel_op_hoofddomein = False
        self.tenant.save()
        for pad in ("/winkel/bloemkiezer/", "/winkel/bloemkiezer/pizza/"):
            html = self._get(pad).content.decode()
            self.assertIn('class="winkel-boven wp-zoekkop"', html, pad)
            self.assertIn('class="winkel-kruimel"', html, pad)
            self.assertIn('class="winkel-blok"', html, pad)
            self.assertNotIn('class="kruimel"', html, pad)

    def test_lege_keuze_en_onbekend(self) -> None:
        html = self._get("/winkel/bloemkiezer/desem-onderhouden/").content.decode()
        self.assertIn("Hiervoor hebben we nu niets op voorraad.", html)
        self.assertEqual(self._get("/winkel/bloemkiezer/taart/").status_code, 404)

    def test_webshopvenster_linkt_naar_het_assortiment(self) -> None:
        html = self._get("/bloemkiezer/venster/").content.decode()
        self.assertIn('data-bk-keuze="pizza"', html)
        self.assertIn(f"?product={self.lennox.pk}", html)
        self.tenant.winkelpaginas_aan = False
        self.tenant.save()
        self.assertEqual(self._get("/bloemkiezer/venster/").status_code, 404)

    def test_in_sitemap(self) -> None:
        xml = self._get("/winkel/sitemap.xml").content.decode()
        self.assertIn(f"<loc>https://{HOST}/winkel/bloemkiezer/</loc>", xml)
        self.assertIn(f"<loc>https://{HOST}/winkel/bloemkiezer/koek-en-gebak/</loc>", xml)

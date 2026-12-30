"""Vraagpagina's als pagina (docs/features/winkelpaginas.md, "Vraagpagina's").

Wat hier vastligt: overzicht en vraag met FAQPage-markup, antwoord als eerste alinea, 404 voor
een concept of met het vinkje uit, en de winkelsitemap.
"""

from __future__ import annotations

import json
import re
from typing import Any

from shop.tests_services_kennisvragen import KennisvraagBasis
from shop.tests_winkelpagina import HOST

OVERZICHT = "/winkel/kennis/vragen/"


def _jsonld(html: str) -> dict[str, Any]:
    blok = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
    assert blok is not None
    data: dict[str, Any] = json.loads(blok.group(1))
    return data


class KennisvraagPaginaTests(KennisvraagBasis):
    def test_overzicht_met_faqpage(self) -> None:
        self._vraag()
        resp = self._get(OVERZICHT)
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn('href="/winkel/kennis/vragen/wat-is-t65/"', html)
        data = _jsonld(html)["@graph"][0]
        self.assertEqual(data["@type"], "FAQPage")
        vraag = data["mainEntity"][0]
        self.assertEqual(vraag["name"], "Wat is T65 in Nederland?")
        self.assertTrue(vraag["acceptedAnswer"]["text"].startswith("Een goede tarwebloem"))
        self.assertEqual(vraag["url"], f"https://{HOST}/winkel/kennis/vragen/wat-is-t65/")

    def test_vraagpagina_antwoord_eerst_en_product(self) -> None:
        self._vraag()
        resp = self._get("/winkel/kennis/vragen/wat-is-t65/")
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn('<p class="kennis__intro">Een goede tarwebloem van de molen.</p>', html)
        self.assertIn(f'href="/winkel/{self.lennox.slug}/"', html)
        data = _jsonld(html)["@graph"][0]
        self.assertEqual(data["mentions"][0]["name"], self.lennox.name)

    def test_concept_en_vinkje_uit_geven_404(self) -> None:
        self._vraag(gepubliceerd=False)
        self.assertEqual(self._get("/winkel/kennis/vragen/wat-is-t65/").status_code, 404)
        self.assertEqual(self._get(OVERZICHT).status_code, 404)

    def test_in_de_sitemap(self) -> None:
        self._vraag()
        xml = self._get("/winkel/sitemap.xml").content.decode()
        self.assertIn(f"https://{HOST}/winkel/kennis/vragen/</loc>", xml)
        self.assertIn(f"https://{HOST}/winkel/kennis/vragen/wat-is-t65/</loc>", xml)

    def test_productpagina_linkt_naar_zijn_vragen(self) -> None:
        self._vraag()
        self._vraag(slug="concept", vraag="Nog niet?", gepubliceerd=False)
        html = self._get(f"/winkel/{self.lennox.slug}/").content.decode()
        self.assertIn("Vragen over dit product", html)
        self.assertIn('href="/winkel/kennis/vragen/wat-is-t65/"', html)
        self.assertNotIn("/winkel/kennis/vragen/concept/", html)

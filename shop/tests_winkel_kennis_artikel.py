"""Artikelen in de kennisrubriek als pagina (docs/features/winkelpaginas.md, "Artikelen").

Wat hier vastligt: render met tussenkoppen en knoppen, titel en beschrijving, ``Article``-markup,
404 voor een concept, met het vinkje uit of bij een andere bakkerij, de vaste kennispagina's
blijven winnen van het artikeladres, de links vanaf bloemtypen, bloemkiezer en vragen over
hetzelfde onderwerp, en de sitemap.
"""

from __future__ import annotations

from core.models import Tenant
from products.services.kennis import zet_kenmerken
from shop.services.kennisvragen import zet_kennisvraag
from shop.tests_services_kennisartikelen import KennisartikelBasis
from shop.tests_winkel_kennis import _jsonld
from shop.tests_winkelpagina import HOST

ARTIKEL = "/winkel/kennis/biologisch-en-lokaal-graan/"


class ArtikelPaginaTests(KennisartikelBasis):
    def setUp(self) -> None:
        super().setUp()
        zet_kenmerken(self.lennox, [{"sleutel": "Type", "waarde": "T55"}])
        self._artikel()

    def test_pagina_met_koppen_knoppen_en_meta(self) -> None:
        resp = self._get(ARTIKEL)
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn("<h1", html)
        self.assertIn("Waarom wij bakken met biologisch en lokaal graan</h1>", html)
        self.assertIn("<h2>Waarom een keurmerk</h2>", html)
        self.assertIn("Wij laten het controleren. Ons certificaat: Skal 1.", html)
        self.assertIn('href="/winkel/bloemkiezer/">Naar de bloemkiezer</a>', html)
        self.assertIn("Waarom wij bakken met biologisch en lokaal graan | De Korenschoof", html)
        self.assertIn('content="Waarom wij bakken met biologisch en lokaal graan."', html)
        self.assertIn(f'<link rel="canonical" href="https://{HOST}{ARTIKEL}">', html)
        self.assertNotIn('name="robots"', html)
        artikel = _jsonld(html)["@graph"][0]
        self.assertEqual(artikel["@type"], "Article")
        self.assertEqual(artikel["headline"], "Waarom wij bakken met biologisch en lokaal graan")
        self.assertIn("Waarom een keurmerk", artikel["articleBody"])

    def test_concept_vinkje_uit_en_andere_bakkerij(self) -> None:
        self._artikel(slug="concept", titel="Nog niet", gepubliceerd=False)
        self.assertEqual(self._get("/winkel/kennis/concept/").status_code, 404)
        self.assertEqual(self._get("/winkel/kennis/bestaat-niet/").status_code, 404)
        Tenant.objects.create(name="Ander", slug="ander", domain="ander.test", domain_verified=True)
        self.assertEqual(self.client.get(ARTIKEL, HTTP_HOST="ander.test").status_code, 404)
        self.tenant.winkelpaginas_aan = False
        self.tenant.save()
        self.assertEqual(self._get(ARTIKEL).status_code, 404)

    def test_vaste_kennispaginas_blijven_winnen(self) -> None:
        html = self._get("/winkel/kennis/bloemtypen/").content.decode()
        self.assertIn("De typen naast elkaar", html)
        self.assertEqual(self._get("/winkel/kennis/watertemperatuur/").status_code, 200)

    def test_bloemtypen_en_bloemkiezer_linken_naar_het_artikel(self) -> None:
        for pad in ("/winkel/kennis/bloemtypen/", "/winkel/bloemkiezer/"):
            with self.subTest(pad=pad):
                html = self._get(pad).content.decode()
                self.assertIn(f'href="{ARTIKEL}"', html)

    def test_vraag_over_hetzelfde_onderwerp_linkt_naar_het_artikel(self) -> None:
        for slug, onderwerp in (("is-het-bio", "bloem"), ("desem-koud", "desem")):
            zet_kennisvraag(
                self.tenant,
                slug=slug,
                vraag=f"Vraag {slug}?",
                antwoord="Ja.",
                onderwerp=onderwerp,
                gepubliceerd=True,
            )
        bloem = self._get("/winkel/kennis/vragen/is-het-bio/").content.decode()
        self.assertIn(f'href="{ARTIKEL}"', bloem)
        desem = self._get("/winkel/kennis/vragen/desem-koud/").content.decode()
        self.assertNotIn(f'href="{ARTIKEL}"', desem)

    def test_in_de_sitemap(self) -> None:
        xml = self._get("/winkel/sitemap.xml").content.decode()
        self.assertIn(f"<loc>https://{HOST}{ARTIKEL}</loc>", xml)

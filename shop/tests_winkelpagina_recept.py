"""Winkelpagina van een recept (docs/features/winkelpaginas.md, "Recepten").

Wat hier vastligt: een recept met inhoud krijgt de receptpagina met tijdlijn, producten en
``Recipe``-markup; ingrediënten linken naar de eigen producten; een product van een andere
bakkerij of een verborgen product komt er nooit op; een recept zonder inhoud houdt de gewone
pagina met "Gratis downloaden"; het querybudget ligt vast. Herkomst: "Biologisch" bij een
product alleen via ``bio_claim`` (fail-closed), en bij bloem of meel (kenmerk Type) linkt de
pagina naar de gepubliceerde artikelen over bloem van dezelfde bakkerij.
"""

from __future__ import annotations

import datetime
import json
import re
from types import SimpleNamespace
from typing import Any
from unittest import mock

from django.core.files.base import ContentFile
from django.test import SimpleTestCase

from api.tests.test_webshop_order_digitaal import PDF
from core.models import Tenant
from products.models import Product, ProductCategory
from products.services.kennis import zet_kenmerken
from products.services.receptinhoud import zet_receptinhoud
from products.services.receptkoppeling import zet_receptproducten
from shop.seo_recept import recept_jsonld
from shop.services.kennisartikelen import zet_kennisartikel
from shop.services.receptpagina import Deel
from shop.tests_services_receptpagina import INHOUD
from shop.tests_winkelpagina import WinkelpaginaBasis


class ReceptBasis(WinkelpaginaBasis):
    """Een recept met Lennox in de koppeling; zelf zonder tests."""

    def setUp(self) -> None:
        super().setUp()
        self.recepten = ProductCategory.objects.create(
            tenant=self.tenant, name="Recepten", slug="recepten"
        )
        self.recept = Product.objects.create(
            tenant=self.tenant, name="Masteluin, recept", is_digitaal=True, is_active=True
        )
        self.recept.download_bestand.save("m.pdf", ContentFile(PDF))
        self.recept.categories.add(self.recepten)
        zet_receptproducten(self.recept, [self.lennox.pk])
        self.recept_url = f"/winkel/{self.recept.slug}/"

    def _jsonld(self, html: str) -> dict[str, Any]:
        blok = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
        assert blok is not None
        data: dict[str, Any] = json.loads(blok.group(1))
        return data


class ReceptpaginaTests(ReceptBasis):
    def test_zonder_inhoud_gratis_downloaden(self) -> None:
        html = self._get(self.recept_url).content.decode()
        self.assertIn("Gratis downloaden", html)
        self.assertIn("Je krijgt de pdf per mail.", html)
        self.assertNotIn("Nu niet leverbaar", html)
        self.assertNotIn("rc-tijdlijn", html)

    def test_receptpagina_met_tijdlijn_producten_en_links(self) -> None:
        zet_receptinhoud(self.recept, INHOUD)
        html = self._get(self.recept_url).content.decode()
        self.assertIn("Drie grote broden van tarwe met een vleugje rogge.", html)
        self.assertIn('class="rc-tijdlijn"', html)
        self.assertIn("07:00", html)
        self.assertIn(f'<td><a href="/winkel/{self.lennox.slug}/">tarwebloem</a></td>', html)
        self.assertIn("<td>water van 24 °C</td>", html)
        self.assertIn('class="rc-verloop__rust"', html)
        self.assertIn('class="rc-genummerd"', html)
        self.assertIn("binnen 2 dagen", html)
        self.assertIn("Wat je nodig hebt", html)
        self.assertIn("vanaf", html)
        self.assertIn("€ 3,75", html)
        self.assertIn("Kies je zak", html)
        self.assertIn(f"?product={self.recept.pk}", html)

    def test_recipe_markup(self) -> None:
        zet_receptinhoud(self.recept, INHOUD)
        graaf = self._jsonld(self._get(self.recept_url).content.decode())["@graph"]
        recept = graaf[0]
        self.assertEqual(recept["@type"], "Recipe")
        self.assertEqual(recept["name"], "Masteluin")
        self.assertEqual(recept["inLanguage"], "nl")
        self.assertEqual(recept["author"], {"@type": "Organization", "name": "De Korenschoof"})
        self.assertEqual(
            recept["description"],
            "Drie grote broden van tarwe met een vleugje rogge. Recept voor thuis, in twee dagen.",
        )
        self.assertEqual(recept["recipeYield"], ["3", "3 broden"])
        self.assertEqual(recept["recipeCategory"], "Brood")
        self.assertEqual((recept["cookTime"], recept["totalTime"]), ("PT40M", "PT32H"))
        self.assertEqual(
            [t["name"] for t in recept["tool"]], ["rijsmandje van 24 cm", "thermometer"]
        )
        self.assertEqual(recept["keywords"], "masteluin, desembrood")
        self.assertIn("datePublished", recept)
        self.assertNotIn("recipeCuisine", recept)
        self.assertEqual(
            recept["recipeIngredient"], ["1.560 g tarwebloem", "1.030 g water van 24 °C"]
        )
        secties = recept["recipeInstructions"]
        self.assertEqual([s["name"] for s in secties], ["Het hoofddeeg", "De oven"])
        eerste = secties[0]["itemListElement"][0]
        self.assertEqual(eerste["name"], "07:00 Hoofddeeg")
        self.assertEqual(eerste["text"], "1.560 g tarwebloem, 1.030 g water van 24 °C. Meng alles.")
        self.assertTrue(eerste["url"].endswith("#het-hoofddeeg-1"))
        keuze = secties[0]["itemListElement"][3]
        self.assertEqual(keuze["text"], "Binnen 2 dagen. Langzaam rijzen.")
        self.assertEqual(secties[1]["itemListElement"][1]["name"], "De oven, stap 2")
        self.assertEqual(graaf[1]["@type"], "BreadcrumbList")
        self.assertNotIn("Offer", json.dumps(graaf))

    def test_elke_stap_in_de_markup_heeft_een_anker_op_de_pagina(self) -> None:
        zet_receptinhoud(self.recept, INHOUD)
        html = self._get(self.recept_url).content.decode()
        for sectie in self._jsonld(html)["@graph"][0]["recipeInstructions"]:
            for stap in sectie["itemListElement"]:
                self.assertIn(f'id="{stap["url"].split("#")[1]}"', html)

    def test_bakker_als_auteur_en_feiten_op_de_pagina(self) -> None:
        zet_receptinhoud(self.recept, INHOUD)
        self.tenant.winkelpaginas_auteur = "Sanne de Vries, bakker"
        self.tenant.save()
        html = self._get(self.recept_url).content.decode()
        self.assertEqual(
            self._jsonld(html)["@graph"][0]["author"],
            {
                "@type": "Person",
                "name": "Sanne de Vries",
                "worksFor": {"@type": "Organization", "name": "De Korenschoof"},
                "jobTitle": "bakker",
            },
        )
        self.assertIn("Recept voor thuis · in twee dagen", html)
        self.assertIn("Bakken 40 minuten", html)
        self.assertIn("Totaal ongeveer 32 uur", html)
        self.assertIn("Verder nodig: rijsmandje van 24 cm, thermometer", html)

    def test_verborgen_of_vreemd_product_niet_op_de_pagina(self) -> None:
        zet_receptinhoud(self.recept, INHOUD)
        self.lennox.hide_from_webshop = True
        self.lennox.save()
        html = self._get(self.recept_url).content.decode()
        self.assertNotIn("Wat je nodig hebt", html)
        self.assertNotIn(f"/winkel/{self.lennox.slug}/", html)

    def test_recept_van_andere_bakkerij_geeft_404(self) -> None:
        zet_receptinhoud(self.recept, INHOUD)
        self.assertEqual(self._get(self.recept_url).status_code, 200)
        self.assertEqual(self.client.get(self.recept_url, HTTP_HOST="ander.test").status_code, 404)

    def test_querybudget(self) -> None:
        zet_receptinhoud(self.recept, INHOUD)
        self._get(self.recept_url)  # warme caches (tenant, branding)
        # productpagina (25) zonder verzendbeleid (2), plus de receptproducten met prijzen,
        # varianten, variantprijzen en de standaardcategorie (5), plus de deur-check van de
        # bestellink (standaardprijscategorie, 1), plus de vraagpagina's (1)
        # plus wie een geldig certificaat heeft en welke producten bloem of meel zijn (2)
        with self.assertNumQueries(32):
            self.assertEqual(self._get(self.recept_url).status_code, 200)


ARTIKEL = "/winkel/kennis/biologisch-en-lokaal-graan/"


class ReceptHerkomstTests(ReceptBasis):
    def setUp(self) -> None:
        super().setUp()
        zet_receptinhoud(self.recept, INHOUD)

    def _artikel(self, tenant: Tenant | None = None, **extra: Any) -> None:
        velden: dict[str, Any] = {
            "slug": "biologisch-en-lokaal-graan",
            "titel": "Waarom wij bakken met biologisch en lokaal graan",
            "beschrijving": "Waarom wij bakken met biologisch en lokaal graan.",
            "tekst": "Wij laten het controleren.",
            "onderwerp": "bloem",
            "gepubliceerd": True,
            **extra,
        }
        zet_kennisartikel(tenant or self.tenant, **velden)

    def test_biologisch_alleen_met_geldige_certificaten(self) -> None:
        html = self._get(self.recept_url).content.decode()
        self.assertNotIn('class="rc-prod__bio"', html)
        self._certificaten()
        html = self._get(self.recept_url).content.decode()
        self.assertIn('<span class="rc-prod__bio">Biologisch</span>', html)

    def test_bloem_of_meel_linkt_naar_het_artikel(self) -> None:
        self._artikel()
        self.assertNotIn(f'href="{ARTIKEL}"', self._get(self.recept_url).content.decode())
        zet_kenmerken(self.lennox, [{"sleutel": "Type", "waarde": "T55"}])
        html = self._get(self.recept_url).content.decode()
        self.assertIn(
            f'href="{ARTIKEL}">Waarom wij bakken met biologisch en lokaal graan</a>', html
        )

    def test_geen_concept_of_artikel_van_andere_bakkerij(self) -> None:
        zet_kenmerken(self.lennox, [{"sleutel": "Type", "waarde": "T55"}])
        ander = Tenant.objects.create(name="Ander", slug="ander", domain="ander.test")
        self._artikel(tenant=ander)
        self._artikel(slug="concept", titel="Nog niet", gepubliceerd=False)
        html = self._get(self.recept_url).content.decode()
        self.assertNotIn(f'href="{ARTIKEL}"', html)
        self.assertNotIn("Nog niet", html)
        self.assertNotIn("Verder lezen", html)


class ReceptSectieNaamTests(SimpleTestCase):
    def test_deel_zonder_kop_krijgt_de_naam_van_het_recept(self) -> None:
        """Search Console (19 nov): "Missing field name (in recipeInstructions)" bij de tijdlijn
        bovenaan "desem opstarten", een deel zonder kop."""
        stap = {"naam": "Dag 1", "tekst": "Aanzetten.", "anker": "deel-1"}
        deel = Deel(kop="", titel="", intro="", tijdlijn=[stap])
        weergave = SimpleNamespace(
            titel="Desem opstarten",
            delen=[deel],
            ingredienten=[],
            ondertitel="",
            duur="",
            kenmerken=[],
            categorie="",
            tijden={},
            gereedschap=[],
            trefwoorden=[],
        )
        nu = datetime.datetime(2026, 11, 20)
        recept = SimpleNamespace(created_at=nu, updated_at=nu)
        with mock.patch("shop.seo_recept.organisatie_jsonld", return_value={}):
            data = json.loads(
                recept_jsonld(
                    recept,  # type: ignore[arg-type]
                    weergave,  # type: ignore[arg-type]
                    url="u",
                    beeld="",
                    tenant=SimpleNamespace(winkelpaginas_auteur=""),  # type: ignore[arg-type]
                    kruimels=[],
                )
            )
        sectie = data["@graph"][0]["recipeInstructions"][0]
        self.assertEqual(sectie["name"], "Desem opstarten")
        self.assertEqual(sectie["itemListElement"][0]["name"], "Dag 1")

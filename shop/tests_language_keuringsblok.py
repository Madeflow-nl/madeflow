"""Keuringsblok en kleine winkelresten in de paginataal (COMMIT_46T029).

Keuringsblok onder de productpagina als hele zinnen met controleorgaan, nummer en datum
letterlijk ingevuld; productpaneel (aria-label, "Alles over dit product") en "extra" in de
datumbalk. NL woordelijk gelijk.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings

from core.test_base import TwoTenantTestCase
from shop.tests_winkelpagina import HOST, WinkelpaginaBasis
from sourcing.models_certificaat import BioCertificaat

KEURING = {
    "nl": (
        '<h2 id="keuring">Keuring en certificaten</h2>',
        "<p>Gecontroleerd door Skal Biocontrole.</p>",
        "<p>Certificaat NL-BIO-LG, geldig tot 1 januari 2099.</p>",
        "<strong>Onze bakkerij</strong>",
        "<p>Gecontroleerd door Skal Biocontrole (nummer XX-BIO-99.0001).</p>",
        "<p>Laatste inspectie: 3 maart 2026, goedgekeurd.</p>",
    ),
    "en": (
        '<h2 id="keuring">Inspection and certificates</h2>',
        "<p>Certificate NL-BIO-LG, valid until 1 January 2099.</p>",
        "<strong>Our bakery</strong>",
        "<p>Inspected by Skal Biocontrole (number XX-BIO-99.0001).</p>",
        "<p>Last inspection: 3 March 2026, approved.</p>",
    ),
    "de": (
        "<p>Kontrolliert von Skal Biocontrole.</p>",
        "<p>Letzte Kontrolle: 3. März 2026, bestanden.</p>",
    ),
    "fr": (
        "<p>Certificat NL-BIO-LG, valable jusqu’au 1 janvier 2099.</p>",
        "<strong>Notre boulangerie</strong>",
    ),
}

PANEEL = {
    "nl": (": 'Productdetails'\"", ">Alles over dit product<"),
    "en": (": 'Product details'\"", ">All about this product<"),
    "de": (": 'Produktdetails'\"", ">Alles über dieses Produkt<"),
    "fr": (": 'Détails du produit'\"", ">Tout sur ce produit<"),
}


def _plat(html: str) -> str:
    html = " ".join(html.split())
    return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))


class KeuringsblokTalenTests(WinkelpaginaBasis):
    def test_keuringsblok_in_vier_talen(self) -> None:
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        self._certificaten()
        BioCertificaat.objects.filter(supplier=None).update(laatste_inspectie=date(2026, 3, 3))
        cache.clear()
        for taal, teksten in KEURING.items():
            self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
            html = _plat(self.client.get(self.url, HTTP_HOST=HOST).content.decode())
            for tekst in teksten:
                with self.subTest(taal=taal, tekst=tekst):
                    self.assertIn(tekst, html)


@override_settings(ALLOWED_HOSTS=["*"])
class WinkelrestenTalenTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.webshop_dag_vooraf = True
        self.tenant.website_theme_enabled = False
        self.tenant.save()
        cache.clear()

    def html(self, taal: str, url: str) -> str:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
        response = client.get(url, HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        return _plat(response.content.decode())

    def test_paneel_en_datumbalk(self) -> None:
        for taal, teksten in PANEEL.items():
            html = self.html(taal, "/assortiment/?browse=1")
            for tekst in teksten:
                with self.subTest(taal=taal, tekst=tekst):
                    self.assertIn(tekst, html)

    def test_extra_in_datumbalk_via_de_catalogus(self) -> None:
        # "extra" is in alle vier talen gelijk; de bron moet de gedeelde msgid gebruiken.
        bron = (Path(settings.BASE_DIR) / "templates/webshop/products/_date_bar.html").read_text()
        self.assertIn('{% translate "extra" context "kalender" %}', bron)
        self.assertNotIn("x-cloak>extra<", bron)

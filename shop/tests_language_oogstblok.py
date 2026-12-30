"""Oogstblok en vragenkop onder de productpagina in de paginataal (COMMIT_46T028).

Kop, kolomkoppen en "Bron:" vertaald; de bronregel is een hele zin in vier varianten. Waarden,
lab, partij, leverancier en de kennislinks (eigen inhoud, besluit 2a) blijven letterlijk, de
kennislinks met lang="nl". De kennispagina zelf houdt een NL-bronregel. NL woordelijk gelijk.
"""

from __future__ import annotations

from datetime import date

from django.conf import settings
from django.core.cache import cache
from django.utils import translation

from shop.services.kennisvragen import zet_kennisvraag
from shop.services.productpagina import bron_regel
from shop.tests_winkelpagina import HOST, WinkelpaginaBasis
from sourcing.services.analyse import zet_analyse

VERWACHT = {
    "nl": (
        "<h2>Vragen over dit product</h2>",
        "<h2>Oogst 2026, gemeten</h2>",
        '<th scope="col">Meting</th>',
        "Bron: SPNA, rapport van 4 september 2026, partij Tarwe B2 van Landgoud.",
    ),
    "en": (
        "<h2>Questions about this product</h2>",
        "<h2>Harvest 2026, measured</h2>",
        '<th scope="col">Result</th>',
        "Source: SPNA, report of 4 September 2026, batch Tarwe B2 from Landgoud.",
        'lang="nl">Alle metingen van oogst 2026, met uitleg</a>',
    ),
    "de": (
        "<h2>Ernte 2026, gemessen</h2>",
        "Quelle: SPNA, Prüfbericht vom 4. September 2026, Partie Tarwe B2 von Landgoud.",
    ),
    "fr": ("<h2>Récolte 2026, mesurée</h2>", "Source : SPNA, rapport du 4 septembre 2026"),
}


class OogstblokTalenTests(WinkelpaginaBasis):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        zet_analyse(
            supplier=self.landgoud,
            product=self.lennox,
            oogstjaar=2026,
            partij="Tarwe B2",
            lab="SPNA",
            rapportdatum=date(2026, 9, 4),
            waarden=[{"sleutel": "Eiwit", "waarde": "13,3", "eenheid": "%"}],
        )
        zet_kennisvraag(
            self.tenant,
            slug="wat-is-t65",
            vraag="Wat is T65 in Nederland?",
            antwoord="Een goede tarwebloem.",
            onderwerp="bloem",
            product_slugs=[str(self.lennox.slug)],
            gepubliceerd=True,
        )
        cache.clear()

    def test_oogstblok_in_vier_talen(self) -> None:
        for taal, teksten in VERWACHT.items():
            self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
            html = " ".join(self.client.get(self.url, HTTP_HOST=HOST).content.decode().split())
            for tekst in teksten:
                with self.subTest(taal=taal, tekst=tekst):
                    self.assertIn(tekst, html.replace(" ", " ").replace("> ", ">"))
            if taal != "nl":
                self.assertIn('<ul class="recepten" lang="nl">', html)

    def test_bronregel_vier_varianten(self) -> None:
        a = {"lab": "", "rapportdatum": date(2026, 9, 4), "partij": "", "leverancier": "Landgoud"}
        with translation.override("en"):
            self.assertEqual(bron_regel(a), "report of 4 September 2026 from Landgoud.")
            self.assertEqual(
                bron_regel({**a, "partij": "B2"}),
                "report of 4 September 2026, batch B2 from Landgoud.",
            )
            self.assertEqual(
                bron_regel({**a, "lab": "SPNA"}), "SPNA, report of 4 September 2026 from Landgoud."
            )
        with translation.override("nl"):
            self.assertEqual(bron_regel(a), "rapport van 4 september 2026 van Landgoud.")

    def test_kennispagina_houdt_nl_bronregel(self) -> None:
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = "en"
        html = self.client.get("/winkel/kennis/oogst-2026/", HTTP_HOST=HOST).content.decode()
        self.assertIn("SPNA, rapport van 4 september 2026, partij Tarwe B2 van Landgoud.", html)

"""Receptpagina: bediening in de paginataal, receptinhoud NL (COMMIT_46T031).

Besluit 2026-11-17: knoppen, koppen en labels vertalen; de receptinhoud, de tijden en de
kennislinks naar de watertemperatuur blijven NL met lang="nl". NL woordelijk gelijk.
"""

from __future__ import annotations

from django.conf import settings
from django.core.cache import cache
from django.core.files.base import ContentFile

from api.tests.test_webshop_order_digitaal import PDF
from products.models import Product, ProductCategory
from products.services.receptinhoud import zet_receptinhoud
from products.services.receptkoppeling import zet_receptproducten
from shop.tests_services_receptpagina import INHOUD
from shop.tests_winkelpagina import HOST, WinkelpaginaBasis

BEDIENING = {
    "nl": (
        'aria-label="Kruimelpad"',
        "Recept voor thuis · ",
        'href="#nodig">Wat je nodig hebt</a>',
        "Gratis pdf om te printen",
        "Alles uit dit recept, uit onze eigen winkel.",
        "vanaf € 3,75",
        ">Kies je zak</a>",
        'aria-label="In dit recept"',
        "Liever op papier?",
        "Gratis, je krijgt hem per mail.",
        ">Pdf aanvragen</a>",
    ),
    "en": (
        'aria-label="Breadcrumb"',
        "Recipe for home · ",
        'href="#nodig">What you need</a>',
        "Free PDF to print",
        "Everything in this recipe, from our own shop.",
        ">Choose your bag</a>",
        'aria-label="In this recipe"',
        "Prefer it on paper?",
        ">Request the PDF</a>",
    ),
    "de": (
        "Rezept für zu Hause · ",
        'href="#nodig">Was du brauchst</a>',
        "Lieber auf Papier?",
        ">PDF anfordern</a>",
    ),
    "fr": (
        "Recette maison · ",
        'href="#nodig">Ce qu’il vous faut</a>',
        "Vous préférez sur papier ?",
        ">Demander le PDF</a>",
    ),
}


class ReceptpaginaTalenTests(WinkelpaginaBasis):
    def setUp(self) -> None:
        super().setUp()
        # Zelfde recept als ReceptpaginaTests, met inhoud.
        recepten = ProductCategory.objects.create(
            tenant=self.tenant, name="Recepten", slug="recepten"
        )
        self.recept = Product.objects.create(
            tenant=self.tenant, name="Masteluin, recept", is_digitaal=True, is_active=True
        )
        self.recept.download_bestand.save("m.pdf", ContentFile(PDF))
        self.recept.categories.add(recepten)
        zet_receptproducten(self.recept, [self.lennox.pk])
        zet_receptinhoud(self.recept, INHOUD)
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        cache.clear()

    def pagina(self, taal: str) -> str:
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
        resp = self.client.get(f"/winkel/{self.recept.slug}/", HTTP_HOST=HOST)
        self.assertEqual(resp.status_code, 200)
        return " ".join(resp.content.decode().split())

    def test_bediening_vertaald_inhoud_nl(self) -> None:
        for taal, teksten in BEDIENING.items():
            html = self.pagina(taal)
            for tekst in teksten:
                with self.subTest(taal=taal, tekst=tekst):
                    self.assertIn(tekst, html)
            with self.subTest(taal=taal, inhoud="nl"):
                # Receptinhoud en kennislinks blijven NL, gemarkeerd met lang="nl".
                self.assertIn("Drie grote broden van tarwe met een vleugje rogge.", html)
                self.assertIn('<p class="rc-inhoud__reken" lang="nl">', html)
                self.assertIn("Reken je watertemperatuur uit", html)

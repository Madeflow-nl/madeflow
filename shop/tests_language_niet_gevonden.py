"""Foutpagina "niet gevonden" in de paginataal (COMMIT_26T010).

De gewone 404 (`404.html`) via een echte aanvraag met taalcookie, en het winkelblok
(`_404_winkel.html`) als partial. NL woordelijk gelijk.
"""

from __future__ import annotations

from django.conf import settings
from django.core.cache import cache
from django.template.loader import render_to_string
from django.test import Client, override_settings
from django.utils import translation

from core.test_base import TwoTenantTestCase

GEWOON = {
    "nl": (
        "<title> Pagina niet gevonden - ",
        "Oeps, deze pagina bestaat niet",
        "De pagina die je zoekt is verplaatst of bestaat niet meer.",
        ">Bekijk alle producten</a>",
        ">Terug naar home</a>",
    ),
    "en": (
        "<title> Page not found - ",
        "Oops, this page does not exist",
        "The page you are looking for has moved or no longer exists.",
        ">View all products</a>",
        ">Back to home</a>",
    ),
    "de": ("Hoppla, diese Seite gibt es nicht", ">Zurück zur Startseite</a>"),
    "fr": ("Oups, cette page n’existe pas", ">Retour à l’accueil</a>"),
}
WINKEL = {
    "nl": ("Deze pagina is er niet (meer)", "Zoek het op, of kies een categorie.", ">Zoeken<"),
    "en": (
        "This page does not exist (any more)",
        "Search for it, or choose a category.",
        ">Search<",
    ),
    "de": ("Diese Seite gibt es nicht (mehr)", "Such danach oder wähle eine Kategorie."),
    "fr": ("Cette page n’existe pas (ou plus)", "Recherchez-le ou choisissez une catégorie."),
}


class NietGevondenTalenTests(TwoTenantTestCase):
    def test_gewone_404_in_de_paginataal(self) -> None:
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        cache.clear()
        for taal, teksten in GEWOON.items():
            client = Client(HTTP_HOST=self.TENANT_DOMAIN)
            client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
            resp = client.get("/deze-pagina-bestaat-echt-niet/")
            self.assertEqual(resp.status_code, 404)
            html = " ".join(resp.content.decode().split())
            for tekst in teksten:
                with self.subTest(taal=taal, tekst=tekst):
                    self.assertIn(tekst, html)

    @override_settings(ROOT_URLCONF="shop.urls")
    def test_winkelblok_in_de_paginataal(self) -> None:
        for taal, teksten in WINKEL.items():
            with translation.override(taal):
                html = " ".join(render_to_string("webshop/_404_winkel.html", {}).split())
            for tekst in teksten:
                with self.subTest(taal=taal, tekst=tekst):
                    self.assertIn(tekst, html)

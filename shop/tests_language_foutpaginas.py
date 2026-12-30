"""Foutpagina's "even wachten" (403) en "even opnieuw" (CSRF-403) in de paginataal (26T011).

Beide views draaien op een echte webshopaanvraag met taalcookie; NL woordelijk gelijk.
"""

from __future__ import annotations

from collections.abc import Callable

from django.conf import settings
from django.core.cache import cache
from django.http import HttpRequest, HttpResponse
from django.test import Client, override_settings
from django.utils import translation

from bakery_backoffice.views import csrf_failure
from core.test_base import TwoTenantTestCase
from shop.views.errors import custom_403

WACHTEN = {
    "nl": (
        "<title> Even wachten - ",
        '<h1 class="error-title">Even wachten</h1>',
        "daarom hebben we het even geblokkeerd. Wacht een minuutje en probeer het opnieuw.",
        ">Terug naar de webshop</a>",
    ),
    "en": (
        "<title> Please wait a moment - ",
        "You tried this a few times in quick succession, so we have blocked it for a moment.",
        ">Back to the webshop</a>",
    ),
    "de": (
        "Bitte kurz warten",
        "Warte eine Minute und versuch es noch einmal.",
        "Zurück zum Webshop",
    ),
    "fr": (
        "Veuillez patienter",
        "Attendez une minute et réessayez.",
        "Retour à la boutique en ligne",
    ),
}
OPNIEUW = {
    "nl": (
        "<title> Even opnieuw - ",
        "Even opnieuw, graag</h1>",
        "Je was te lang weg of de pagina is verlopen, daardoor lukte het versturen niet.",
        "Klik hieronder, dan pak je het weer op waar je was.",
        ">Probeer het opnieuw</a>",
    ),
    "en": (
        "<title> Try again - ",
        "Please try again</h1>",
        "You were away too long or the page expired, so sending did not work.",
        "Click below to pick up where you left off.",
        ">Try again</a>",
    ),
    "de": ("Bitte noch einmal</h1>", "Klick unten, dann machst du dort weiter, wo du warst."),
    "fr": (
        "Encore une fois, s’il vous plaît</h1>",
        "Cliquez ci-dessous pour reprendre là où vous en étiez.",
    ),
}


@override_settings(ROOT_URLCONF="shop.urls")
class FoutpaginaTalenTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        cache.clear()

    def _verzoek(self, taal: str) -> HttpRequest:
        client = Client(HTTP_HOST=self.TENANT_DOMAIN)
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
        verzoek: HttpRequest = client.get("/herroepen/").wsgi_request
        return verzoek

    def _controleer(
        self, teksten: dict[str, tuple[str, ...]], maak: Callable[[HttpRequest], HttpResponse]
    ) -> None:
        for taal, regels in teksten.items():
            verzoek = self._verzoek(taal)
            with translation.override(taal):
                resp = maak(verzoek)
            self.assertEqual(resp.status_code, 403)
            html = " ".join(resp.content.decode().split())
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)

    def test_even_wachten_in_de_paginataal(self) -> None:
        self._controleer(WACHTEN, custom_403)

    def test_even_opnieuw_in_de_paginataal(self) -> None:
        self._controleer(OPNIEUW, csrf_failure)

    def test_zonder_terugknop_de_verversregel(self) -> None:
        verzoek = self._verzoek("en")
        verzoek.path = ""
        with translation.override("en"):
            html = csrf_failure(verzoek).content.decode()
        self.assertIn("Refresh the page and try again.", html)

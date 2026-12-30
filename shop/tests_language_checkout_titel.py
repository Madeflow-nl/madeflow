"""Paginatitel van de checkout in vier talen (tekstbatch 49T018)."""

from __future__ import annotations

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings

from core.test_base import TwoTenantTestCase

TITELS = {
    "nl": ("<title>Afrekenen | {naam}</title>", 'content="Bestellen | {naam}"'),
    "en": ("<title>Checkout | {naam}</title>", 'content="Order | {naam}"'),
    "de": ("<title>Zur Kasse | {naam}</title>", 'content="Bestellen | {naam}"'),
    "fr": ("<title>Passer commande | {naam}</title>", 'content="Commander | {naam}"'),
}


@override_settings(ALLOWED_HOSTS=["*"])
class CheckoutTitelLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        cache.clear()

    def html(self, language: str) -> str:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = client.get("/bestellen/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        return (
            " ".join(response.content.decode().split())
            .replace("<title> ", "<title>")
            .replace(" </title>", "</title>")
        )

    def test_titel_volgt_de_taal_zonder_streep(self) -> None:
        for language, regels in TITELS.items():
            with self.subTest(language=language):
                html = self.html(language)
                for regel in regels:
                    self.assertIn(regel.format(naam=self.tenant.name), html)
                self.assertNotIn("\u2014", html.split("</title>")[0])

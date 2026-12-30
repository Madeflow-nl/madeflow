"""Lege lade van de winkelweergave rijen in vier talen (tekstbatch 46T005)."""

from __future__ import annotations

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings

from core.test_base import TwoTenantTestCase
from orders.models import PickupLocation

LADE = {
    "nl": ("Je mandje is nog leeg", "Vaak gekozen", "Gratis op te halen in Korendorp."),
    "en": ("Your basket is still empty", "Popular choices", "Free collection in Korendorp."),
    "de": ("Dein Warenkorb ist noch leer", "Oft gewählt", "Kostenlos abholen in Korendorp."),
    "fr": ("Votre panier est encore vide", "Souvent choisis", "Retrait gratuit à Korendorp."),
}


@override_settings(ALLOWED_HOSTS=["*"])
class LegeLadeLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.webshop_dag_vooraf = False
        self.tenant.website_theme_enabled = False
        self.tenant.winkel_weergave = "rijen"
        self.tenant.fulfilment_mode = "pickup_only"
        self.tenant.save()
        PickupLocation.objects.create(tenant=self.tenant, name="Korendorp", open_days=[1, 2, 3])
        cache.clear()

    def html(self, language: str) -> str:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = client.get("/assortiment/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        return " ".join(response.content.decode().split())

    def test_empty_drawer_follows_language(self) -> None:
        for language, texts in LADE.items():
            with self.subTest(language=language):
                html = self.html(language)
                for text in texts:
                    self.assertIn(text, html)

    def test_dutch_only_tenant_ignores_foreign_cookie(self) -> None:
        self.tenant.language_pack = "nl"
        self.tenant.save()
        cache.clear()
        html = self.html("en")
        self.assertIn("Gratis op te halen in Korendorp.", html)
        self.assertNotIn("Free collection", html)

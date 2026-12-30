"""Open bestelling na terugkomst uit Mollie in de taal van de bezoeker (tekstbatch 51T014)."""

from __future__ import annotations

import uuid

from django.conf import settings
from django.core.cache import cache
from django.template.loader import render_to_string
from django.test import Client, override_settings
from django.utils import translation

from core.test_base import TwoTenantTestCase

_FOUT = {
    "nl": "Deze bestelling is niet gevonden.",
    "en": "This order was not found.",
    "de": "Diese Bestellung wurde nicht gefunden.",
    "fr": "Cette commande est introuvable.",
}


@override_settings(ALLOWED_HOSTS=["*"])
class OpenOrderTaalTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        cache.clear()

    def fout(self, taal: str, aanpassen: bool) -> str:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
        pad = f"/api/open-order/{uuid.uuid4()}/" + ("aanpassen/" if aanpassen else "")
        doe = client.post if aanpassen else client.get
        response = doe(pad, HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 404)
        return str(response.json()["error"])

    def test_onbekende_bestelling_in_de_taal_van_de_bezoeker(self) -> None:
        for taal, tekst in _FOUT.items():
            for aanpassen in (False, True):
                with self.subTest(taal=taal, aanpassen=aanpassen):
                    self.assertEqual(self.fout(taal, aanpassen), tekst)

    def test_kaart_in_vier_talen_en_nl_woordelijk(self) -> None:
        verwacht = {
            "nl": ("Je bestelling staat nog open.", "Verder met betalen", "Iets aanpassen in je"),
            "en": ("Your order is still open.", "Continue to payment", "Change something in"),
            "de": ("Deine Bestellung ist noch offen.", "Weiter zur Zahlung", "Etwas an deiner"),
            "fr": (
                "Votre commande est toujours en attente.",
                "Continuer vers le paiement",
                "Modifier",
            ),
        }
        for taal, teksten in verwacht.items():
            with self.subTest(taal=taal), translation.override(taal):
                html = render_to_string("webshop/checkout/_open_order_kaart.html")
                for tekst in teksten:
                    self.assertIn(tekst, html)
                self.assertEqual(html.count(teksten[1]), 2)

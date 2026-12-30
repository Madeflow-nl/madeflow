"""Activatiepagina van een vaste bestelling als gast: het accountformulier in vier talen (61T027)."""

from __future__ import annotations

import re

from django.conf import settings
from django.test import Client, override_settings

from recurring_orders.services.guest_activation_token import make_activation_token
from recurring_orders.tests_services_guest_activation import WaitingGuestFixture

HOST = "test.localhost"


@override_settings(ALLOWED_HOSTS=["*"])
class ActivatieFormulierTaalTests(WaitingGuestFixture):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = HOST
        self.tenant.domain_verified = True
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["domain", "domain_verified", "language_pack"])
        self.url = f"/vaste-bestelling/activeren/{make_activation_token(self.intent)}/"

    def _formulier(self, taal: str) -> str:
        browser = Client()
        browser.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
        html = browser.get(self.url, HTTP_HOST=HOST).content.decode()
        return re.sub(r"[ \t\n]+", " ", html)

    def test_formulier_in_het_engels(self) -> None:
        en = self._formulier("en")
        self.assertIn(f'<h1 class="auth-title">Your account at {self.tenant.name}</h1>', en)
        self.assertIn("This creates your account and starts your recurring order.", en)
        self.assertIn("Confirm my recurring order</span>", en)
        self.assertNotIn("Je account bij", en)

    def test_formulier_in_het_frans_met_titel(self) -> None:
        fr = self._formulier("fr")
        self.assertIn(f"Votre compte chez {self.tenant.name}", fr)
        self.assertIn("Vous créez ainsi votre compte et lancez votre commande récurrente.", fr)

    def test_formulier_nl_ongewijzigd(self) -> None:
        nl = self._formulier("nl")
        self.assertIn(f'<h1 class="auth-title">Je account bij {self.tenant.name}</h1>', nl)
        self.assertIn("Hiermee maak je je account aan en start je vaste bestelling.", nl)
        self.assertIn("Bevestig mijn vaste bestelling</span>", nl)

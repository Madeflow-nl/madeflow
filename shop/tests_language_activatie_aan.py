"""Activatiepagina van een vaste bestelling als gast: aan en bevestigen in vier talen (61T026)."""

from __future__ import annotations

import re

from django.contrib.auth.models import User
from django.test import Client, override_settings

from accounts.models import CustomerAccount
from customers.models import Customer
from recurring_orders.services.guest_activation_token import make_activation_token
from recurring_orders.tests_services_guest_activation import WaitingGuestFixture

HOST = "test.localhost"
WACHTWOORD = "Brood-Bakken-2026!"


@override_settings(ALLOWED_HOSTS=["*"])
class ActivatieAanTaalTests(WaitingGuestFixture):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = HOST
        self.tenant.domain_verified = True
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["domain", "domain_verified", "language_pack"])
        self.url = f"/vaste-bestelling/activeren/{make_activation_token(self.intent)}/"
        self.browser = Client()

    def _taal(self, taal: str) -> None:
        # Ingelogd wint de profieltaal van de klant (COMMIT_21).
        Customer.objects.filter(pk=self.customer.pk).update(language_preference=taal)

    def _aan(self, taal: str) -> str:
        self._taal(taal)
        self.browser.post(
            self.url,
            {
                "first_name": "Sanne",
                "last_name": "de Boer",
                "new_password1": WACHTWOORD,
                "new_password2": WACHTWOORD,
            },
            HTTP_HOST=HOST,
        )
        html = self.browser.get(self.url, HTTP_HOST=HOST).content.decode()
        return re.sub(r"[ \t\n]+", " ", html)

    def test_aan_in_het_duits(self) -> None:
        de = self._aan("de")
        self.assertIn("Deine wiederkehrende Bestellung ist aktiv", de)
        self.assertIn(", zum ersten Mal am ", de)
        self.assertIn("Du bist angemeldet.", de)
        self.assertIn(">Zu deiner wiederkehrenden Bestellung</a>", de)

    def test_aan_nl_ongewijzigd(self) -> None:
        nl = self._aan("nl")
        self.assertIn("Je vaste bestelling staat aan", nl)
        self.assertIn(", voor het eerst op ", nl)
        self.assertIn(". Je bent ingelogd.</p>", nl)
        self.assertIn(">Naar je vaste bestelling</a>", nl)

    def test_bevestigklik_in_het_frans(self) -> None:
        user = User.objects.create_user(username=self.customer.email, password=WACHTWOORD)
        CustomerAccount.objects.create(user=user, customer=self.customer, tenant=self.tenant)
        self.browser.force_login(user)
        self._taal("fr")
        fr = self.browser.get(self.url, HTTP_HOST=HOST).content.decode()
        self.assertIn("Confirmez votre commande récurrente", fr)
        self.assertIn("Un clic suffit pour lancer votre commande récurrente.", fr)
        self.assertIn("Confirmer ma commande récurrente</button>", fr)

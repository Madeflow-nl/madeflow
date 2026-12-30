"""Meldingen van de activatiepagina van een vaste bestelling als gast in vier talen (61T025).

Ongeldig, verlopen, ander account, adres elders (met en zonder telefoon) en niet beschikbaar.
"""

from __future__ import annotations

import re
from datetime import timedelta
from typing import Any
from unittest.mock import MagicMock, patch

from django.conf import settings
from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.utils import timezone

from recurring_orders.models import RecurringCheckoutIntent
from recurring_orders.services.guest_activation_token import make_activation_token
from recurring_orders.tests_services_guest_activation import WaitingGuestFixture

HOST = "test.localhost"
MOLLIE = "payments.services.PaymentService"


@override_settings(ALLOWED_HOSTS=["*"])
class ActivatieMeldingenTaalTests(WaitingGuestFixture):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = HOST
        self.tenant.domain_verified = True
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.company_phone = "010 1234567"
        self.tenant.save(
            update_fields=["domain", "domain_verified", "language_pack", "company_phone"]
        )
        self.url = f"/vaste-bestelling/activeren/{make_activation_token(self.intent)}/"

    def _tekst(self, taal: str, url: str | None = None, client: Client | None = None) -> Any:
        browser = client or Client()
        browser.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
        response = browser.get(url or self.url, HTTP_HOST=HOST)
        return response, re.sub(r"[ \t\n]+", " ", response.content.decode())

    def _adres_elders(self, taal: str) -> str:
        User.objects.get_or_create(username=self.customer.email)
        with patch(MOLLIE) as service_cls:
            service_cls.return_value.client.customers.get.return_value = MagicMock()
            return str(self._tekst(taal)[1])

    def test_ongeldig_en_verlopen(self) -> None:
        response, de = self._tekst("de", url="/vaste-bestelling/activeren/verzonnen/")
        self.assertEqual(response.status_code, 404)
        self.assertIn("Dieser Link funktioniert nicht", de)
        self.assertIn("Es wurde nichts gestartet und es wird nichts abgebucht.", de)
        RecurringCheckoutIntent.objects.filter(pk=self.intent.pk).update(
            activation_expires_at=timezone.now() - timedelta(minutes=1)
        )
        en = self._tekst("en")[1]
        self.assertIn("This link has expired", en)
        self.assertIn("Order again and choose &quot;Recurring order&quot;.", en)
        self.assertIn(">To our range</a>", en)
        self.assertIn("<title> This link has expired - Default </title>", en)

    def test_ander_account_in_het_frans(self) -> None:
        User.objects.create_user(username=self.customer.email, password="x")
        from accounts.models import CustomerAccount

        CustomerAccount.objects.create(
            user=User.objects.get(username=self.customer.email),
            customer=self.customer,
            tenant=self.tenant,
        )
        browser = Client()
        browser.force_login(User.objects.create_user(username="ander@example.com"))
        fr = self._tekst("fr", client=browser)[1]
        self.assertIn("Vous êtes connecté avec un autre compte", fr)
        self.assertIn("Déconnectez-vous et ouvrez à nouveau le lien", fr)

    def test_adres_elders_met_telefoon_in_het_engels(self) -> None:
        en = self._adres_elders("en")
        self.assertIn("This email address already has an account", en)
        self.assertIn("Contact Default on 010 1234567 and we’ll sort it out together.", en)

    def test_adres_elders_zonder_telefoon_in_het_duits(self) -> None:
        self.tenant.company_phone = ""
        self.tenant.save(update_fields=["company_phone"])
        de = self._adres_elders("de")
        self.assertIn("Melde dich bei Default, dann regeln wir das gemeinsam.", de)

    def test_nl_ongewijzigd(self) -> None:
        nl = self._adres_elders("nl")
        self.assertIn(
            "Daarom kunnen we je vaste bestelling niet online starten. We hebben de machtiging "
            "ingetrokken, er wordt niets afgeschreven. Je losse bestelling gaat gewoon door. "
            "Neem contact op met Default via 010 1234567, dan regelen we het samen.",
            nl,
        )
        self.assertIn("<title> Dit e-mailadres heeft al een account - Default </title>", nl)

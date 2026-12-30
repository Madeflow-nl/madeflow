"""Onderwerp van de wachtwoordmail in de taal van de mail (COMMIT_77T016).

De mail rendert sinds COMMIT_77 in de taal van de klant; het onderwerp kwam als vaste NL-tekst
mee ("Wachtwoord herstellen"). Nu volgt het onderwerp dezelfde taal; de taal van het request
lekt niet en een NL-klant houdt het oude onderwerp.
"""

from __future__ import annotations

from django.contrib.auth.models import User
from django.core import mail
from django.test import override_settings
from django.utils import translation
from django.utils.translation import gettext_noop

from accounts.models import CustomerAccount
from accounts.services import send_account_welcome_email, send_password_link
from core.test_base import MadeFlowTestCase
from customers.models import Customer

ADRES = "klant@example.com"


@override_settings(MAIL_CONTEXT_EMISSION=True)
class WachtwoordmailOnderwerpTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.default_language = "nl"
        self.tenant.save(update_fields=["language_pack", "default_language"])
        user = User.objects.create_user(username=ADRES, email=ADRES, password="geheim-123")
        self.klant = Customer.objects.create(
            tenant=self.tenant, name="Klant Een", email=ADRES, language_preference="fr"
        )
        self.account = CustomerAccount.objects.create(
            user=user, customer=self.klant, tenant=self.tenant, is_active=True
        )

    def onderwerp(self, taal: str, **kwargs: str) -> str:
        self.klant.language_preference = taal
        self.klant.save(update_fields=["language_preference"])
        mail.outbox.clear()
        with translation.override("de" if taal != "de" else "en"):
            send_password_link(self.account, **kwargs)
        return str(mail.outbox[0].subject)

    def test_herstellen_in_de_klanttaal(self) -> None:
        verwacht = {
            "nl": "Wachtwoord herstellen",
            "en": "Reset your password",
            "de": "Passwort zurücksetzen",
            "fr": "Réinitialiser le mot de passe",
        }
        for taal, tekst in verwacht.items():
            with self.subTest(taal=taal):
                onderwerp = self.onderwerp(taal, subject=gettext_noop("Wachtwoord herstellen"))
                self.assertEqual(onderwerp, tekst)

    def test_standaard_en_welkom(self) -> None:
        self.assertEqual(self.onderwerp("fr"), "Définir le mot de passe")
        self.assertEqual(self.onderwerp("nl"), "Wachtwoord instellen")
        mail.outbox.clear()
        send_account_welcome_email(self.account)
        self.assertEqual(mail.outbox[0].subject, f"Welkom bij {self.tenant.name}")
        self.klant.language_preference = "en"
        self.klant.save(update_fields=["language_preference"])
        mail.outbox.clear()
        send_account_welcome_email(self.account)
        self.assertEqual(mail.outbox[0].subject, f"Welcome to {self.tenant.name}")

    def test_vrije_tekst_blijft_letterlijk(self) -> None:
        onderwerp = self.onderwerp("en", subject="Opnieuw instellen - 100% Bakkerij")
        self.assertEqual(onderwerp, "Opnieuw instellen - 100% Bakkerij")

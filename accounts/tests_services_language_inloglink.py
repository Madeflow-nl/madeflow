"""Inloglinkmail in de taal van de klant (77T025); NL woordelijk gelijk."""

from __future__ import annotations

import re

from django.contrib.auth.models import User
from django.core import mail
from django.core.mail import EmailMultiAlternatives
from django.test import override_settings
from django.utils import translation

from accounts.models import CustomerAccount
from accounts.services.magic_link import send_magic_link
from core.test_base import MadeFlowTestCase
from customers.models import Customer

ADRES = "inloglink@example.com"
# Onderwerp | preheader | aanhef | zinnen | knop | geldigheid | reden in de voet
VERWACHT = {
    "nl": "Je inloglink voor {b}|Klik om in te loggen - de link is 15 minuten geldig.|Hoi Klant,|Wat "
    "fijn dat je er weer bent!|Log direct in via de knop hieronder.|Je hebt geen wachtwoord nodig.|"
    "Inloggen en bestellen|De link is 15 minuten geldig. Niet aangevraagd? Negeer deze mail.|Je "
    "ontvangt deze e-mail omdat er een inloglink is aangevraagd voor je account bij {b}.",
    "en": "Your login link for {b}|Click to log in - the link is valid for 15 minutes.|Hi Klant,|"
    "Great to see you again!|Log in straight away with the button below.|You don’t need a "
    "password.|Log in and order|The link is valid for 15 minutes. Didn’t request it? Ignore this "
    "email.|You are receiving this email because a login link was requested for your account with "
    "{b}.",
    "de": "Dein Anmeldelink für {b}|Klicke, um dich anzumelden - der Link ist 15 Minuten gültig.|"
    "Hallo Klant,|Schön, dass du wieder da bist!|Melde dich direkt über den Button unten an.|Du "
    "brauchst kein Passwort.|Anmelden und bestellen|Der Link ist 15 Minuten gültig. Nicht "
    "angefordert? Dann ignoriere diese E-Mail.|Du erhältst diese E-Mail, weil für dein Konto bei {b} "
    "ein Anmeldelink angefordert wurde.",
    "fr": "Votre lien de connexion pour {b}|Cliquez pour vous connecter - le lien est valable 15 "
    "minutes.|Bonjour Klant,|Ravis de vous revoir !|Connectez-vous directement avec le bouton "
    "ci-dessous.|Vous n’avez pas besoin de mot de passe.|Se connecter et commander|Le lien est "
    "valable 15 minutes. Vous ne l’avez pas demandé ? Ignorez cet e-mail.|Vous recevez cet e-mail "
    "parce qu’un lien de connexion a été demandé pour votre compte chez {b}.",
}


@override_settings(MAIL_CONTEXT_EMISSION=True)
class InloglinkTaalTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        user = User.objects.create_user(username=ADRES, email=ADRES, password="geheim-123")
        self.klant = Customer.objects.create(tenant=self.tenant, name="Klant Een", email=ADRES)
        CustomerAccount.objects.create(
            user=user, customer=self.klant, tenant=self.tenant, is_active=True
        )

    def _verstuur(self, taal: str) -> tuple[str, str]:
        Customer.objects.filter(pk=self.klant.pk).update(language_preference=taal)
        mail.outbox.clear()
        with translation.override("de" if taal != "de" else "en"):
            send_magic_link(self.tenant, ADRES)
        bericht = mail.outbox[-1]
        assert isinstance(bericht, EmailMultiAlternatives)
        return str(bericht.subject), re.sub(r"\s+", " ", str(bericht.alternatives[0][0]))

    def test_in_de_taal_van_de_klant(self) -> None:
        for taal, regel in VERWACHT.items():
            onderwerp, *zinnen = regel.format(b=self.tenant.name).split("|")
            with self.subTest(taal=taal):
                kop, html = self._verstuur(taal)
                self.assertEqual(kop, onderwerp)
                for zin in zinnen:
                    self.assertIn(zin, html)

    @override_settings(MAIL_CONTEXT_EMISSION=False)
    def test_zonder_uitrol_nl_ook_bij_een_andere_requesttaal(self) -> None:
        kop, html = self._verstuur("fr")
        self.assertEqual(kop, f"Je inloglink voor {self.tenant.name}")
        self.assertIn("Hoi Klant,", html)

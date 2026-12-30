"""Welkomstmail klant in de mailtaal: context (77T020) en sjabloon (77T021)."""

from __future__ import annotations

import re
from typing import Any, cast

from django.contrib.auth.models import User
from django.core import mail
from django.core.mail import EmailMultiAlternatives
from django.test import override_settings
from django.utils import translation

from accounts.models import CustomerAccount
from accounts.services import send_consumer_welcome_email
from core.test_base import MadeFlowTestCase
from customers.models import Customer

ADRES = "welkom-taal@example.com"
# Onderwerp | preheader | voordelen | knop | dagknoppen
VERWACHT = {
    "nl": "Welkom bij {b}|Je account staat klaar|Je bestelgeschiedenis inzien|Een eerdere bestelling "
    "met een klik opnieuw plaatsen|Je gegevens en e-mailvoorkeuren beheren|Bestellen op rekening|"
    "Naar je account|>Ma<|>Zo<",
    "en": "Welcome to {b}|Your account is ready|View your order history|Reorder a previous order "
    "with one click|Manage your details and email preferences|Order on account|Go to your account|"
    ">Mon<|>Sun<",
    "de": "Willkommen bei {b}|Dein Konto ist bereit|Deine Bestellhistorie ansehen|Eine frühere "
    "Bestellung mit einem Klick erneut aufgeben|Deine Daten und E-Mail-Einstellungen verwalten|Auf "
    "Rechnung bestellen|Zu deinem Konto|>Mo<|>So<",
    "fr": "Bienvenue chez {b}|Votre compte est prêt|Consulter l’historique de vos commandes|Repasser "
    "une commande précédente en un clic|Gérer vos coordonnées et vos préférences e-mail|Commander "
    "sur facture|Accéder à votre compte|>Lun<|>Dim<",
}

# Sjabloon (77T021): banner | intro | kop | inlognaam | wachtwoord | vergeten | lijstkop | herinnering
# | contactkop | reden in de voet
SJABLOON = {
    "nl": "Welkom, Klant!|Je account staat klaar. Hieronder vind je je inloggegevens.|Jouw "
    "inloggegevens|<strong>Inlognaam:</strong>|<strong>Wachtwoord:</strong> het wachtwoord dat je "
    "zelf hebt gekozen|Wachtwoord vergeten?|stel een nieuw wachtwoord in</a>.|Wat kun je met je "
    "account?|Nooit meer vergeten te bestellen?|Kies op welke dag je een herinnering wil ontvangen."
    "|Vragen? Neem contact op|Je ontvangt deze e-mail omdat er bij {b} een account is aangemaakt "
    "voor dit e-mailadres.",
    "en": "Welcome, Klant!|Your account is ready. Your login details are below.|Your login details|"
    "<strong>Username:</strong>|<strong>Password:</strong> the password you chose yourself|Forgot "
    "your password?|set a new password</a>.|What can you do with your account?|Never forget to "
    "order again?|Choose the day on which you want to receive a reminder.|Questions? Get in touch|"
    "You are receiving this email because an account was created with {b} for this email address.",
    "de": "Willkommen, Klant!|Dein Konto ist bereit. Unten findest du deine Anmeldedaten.|Deine "
    "Anmeldedaten|<strong>Benutzername:</strong>|<strong>Passwort:</strong> das Passwort, das du "
    "selbst gewählt hast|Passwort vergessen?|lege ein neues Passwort fest</a>.|Was kannst du mit "
    "deinem Konto machen?|Nie mehr das Bestellen vergessen?|Wähle, an welchem Tag du eine "
    "Erinnerung bekommen möchtest.|Fragen? Melde dich bei uns|Du erhältst diese E-Mail, weil bei {b} "
    "ein Konto für diese E-Mail-Adresse angelegt wurde.",
    "fr": "Bienvenue, Klant !|Votre compte est prêt. Vous trouverez vos identifiants ci-dessous.|"
    "Vos identifiants|<strong>Identifiant :</strong>|<strong>Mot de passe :</strong> le mot de passe "
    "que vous avez choisi|Mot de passe oublié ?|définissez un nouveau mot de passe</a>.|Que "
    "pouvez-vous faire avec votre compte ?|Ne plus jamais oublier de commander ?|Choisissez le jour "
    "où vous souhaitez recevoir un rappel.|Des questions ? Contactez-nous|Vous recevez cet e-mail "
    "parce qu’un compte a été créé chez {b} pour cette adresse e-mail.",
}


@override_settings(MAIL_CONTEXT_EMISSION=True)
class WelkomContextTaalTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        user = User.objects.create_user(username=ADRES, email=ADRES, password="geheim-123")
        self.klant = Customer.objects.create(tenant=self.tenant, name="Klant Drie", email=ADRES)
        self.account = CustomerAccount.objects.create(
            user=user,
            customer=self.klant,
            tenant=self.tenant,
            is_active=True,
            allows_on_account=True,
        )

    def _verstuur(self, taal: str) -> tuple[str, str]:
        from notifications.communication_models import CommunicationContext

        Customer.objects.filter(pk=self.klant.pk).update(language_preference=taal)
        CustomerAccount.objects.filter(pk=self.account.pk).update(consumer_welcome_sent_at=None)
        CommunicationContext.objects.all().delete()  # één event per account
        self.account.refresh_from_db()
        mail.outbox.clear()
        with translation.override("de" if taal != "de" else "en"):
            self.assertTrue(send_consumer_welcome_email(self.account, cast(Any, None)))
        bericht = mail.outbox[-1]
        assert isinstance(bericht, EmailMultiAlternatives)
        return str(bericht.subject), re.sub(r"\s+", " ", str(bericht.alternatives[0][0]))

    def test_in_de_taal_van_de_klant(self) -> None:
        for taal, regel in VERWACHT.items():
            onderwerp, *delen = regel.format(b=self.tenant.name).split("|")
            with self.subTest(taal=taal):
                kop, html = self._verstuur(taal)
                self.assertEqual(kop, onderwerp)
                for deel in delen:
                    self.assertIn(deel, html)

    def test_sjabloon_in_de_taal_van_de_klant(self) -> None:
        self.tenant.company_phone = "0612345678"  # contactblok met kop
        self.tenant.save(update_fields=["company_phone"])
        for taal, regel in SJABLOON.items():
            with self.subTest(taal=taal):
                _kop, html = self._verstuur(taal)
                for deel in regel.format(b=self.tenant.name).split("|"):
                    self.assertIn(deel, html)

    @override_settings(MAIL_CONTEXT_EMISSION=False)
    def test_zonder_uitrol_nl(self) -> None:
        kop, html = self._verstuur("fr")
        self.assertEqual(kop, f"Welkom bij {self.tenant.name}")
        self.assertIn(">Ma<", html)
        self.assertIn("Je bestelgeschiedenis inzien", html)

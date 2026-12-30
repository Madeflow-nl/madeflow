"""Wachtwoord-, uitnodigings- en activatiemail (account_welcome.html) in de mailtaal (77T022-77T024)."""

from __future__ import annotations

import re
from decimal import Decimal

from django.contrib.auth.models import User
from django.core import mail
from django.core.mail import EmailMultiAlternatives
from django.test import override_settings
from django.utils import timezone, translation
from django.utils.translation import gettext_noop

from accounts.models import CustomerAccount
from accounts.services import send_password_link
from accounts.services.consumer_invite import send_consumer_account_invite
from accounts.services.consumer_signup import send_signup_link
from core.test_base import MadeFlowTestCase
from customers.models import Customer
from orders.models import Order

# Per taal: wachtwoordlink | uitnodiging | activatie; elk "onderwerp|zin|zin|...".
WACHTWOORD = {
    "nl": "Welkom bij {b}|Hoi Klant,|Leuk dat je erbij bent! Er is een account voor je aangemaakt bij "
    "{b}. Hiermee kun je eenvoudig bestellen via onze webshop.|Wachtwoord instellen|Vragen? We "
    "helpen je graag!|Je accountgegevens|Inloggen met|Klik op de knop hieronder om je wachtwoord in "
    'te stellen. Daarna kun je inloggen via de knop "Inloggen" rechtsboven op de webshop.',
    "en": "Welcome to {b}|Hi Klant,|Great to have you with us! An account has been created for you "
    "with {b}. With it you can easily order through our webshop.|Set password|Questions? We’re "
    "happy to help!|Your account details|Log in with|Click the button below to set your password. "
    "After that you can log in with the “Log in” button at the top right of the webshop.",
    "de": "Willkommen bei {b}|Hallo Klant,|Schön, dass du dabei bist! Bei {b} wurde ein Konto für "
    "dich angelegt. Damit kannst du ganz einfach über unseren Webshop bestellen.|Passwort "
    "festlegen|Fragen? Wir helfen dir gern!|Deine Kontodaten|Anmelden mit|Klicke auf den Button "
    "unten, um dein Passwort festzulegen. Danach kannst du dich über den Button „Anmelden“ oben "
    "rechts im Webshop anmelden.",
    "fr": "Bienvenue chez {b}|Bonjour Klant,|Ravis de vous compter parmi nous ! Un compte a été créé "
    "pour vous chez {b}. Il vous permet de commander facilement sur notre boutique en ligne.|"
    "Définir le mot de passe|Des questions ? Nous vous aidons volontiers !|Vos informations de "
    "compte|Se connecter avec|Cliquez sur le bouton ci-dessous pour définir votre mot de passe. "
    "Ensuite, vous pourrez vous connecter avec le bouton « Se connecter » en haut à droite de la "
    "boutique en ligne.",
}
UITNODIGING = {
    "nl": "Maak je account aan bij {b}|Nog een klik, dan staat je account klaar|Leuk dat je erbij "
    "bent! Je hebt bij {b} een account aangevraagd. Nog een stap: kies hieronder je wachtwoord, dan "
    "staat je account klaar.|Zodra je account klaarstaat kun je je bestelgeschiedenis terugzien, een "
    "eerdere bestelling met een klik herhalen en een herinnering instellen op je vaste dag.",
    "en": "Create your account with {b}|One more click and your account is ready|Great to have you "
    "with us! You requested an account with {b}. One more step: choose your password below and "
    "your account is ready.|Once your account is ready, you can see your order history, repeat a "
    "previous order with one click and set a reminder on your usual day.",
    "de": "Erstelle dein Konto bei {b}|Noch ein Klick, dann ist dein Konto bereit|Schön, dass du "
    "dabei bist! Du hast bei {b} ein Konto angefragt. Noch ein Schritt: Wähle unten dein Passwort, "
    "dann ist dein Konto bereit.|Sobald dein Konto bereit ist, siehst du deine Bestellhistorie, "
    "wiederholst eine frühere Bestellung mit einem Klick und richtest eine Erinnerung für deinen "
    "festen Tag ein.",
    "fr": "Créez votre compte chez {b}|Encore un clic et votre compte est prêt|Ravis de vous compter "
    "parmi nous ! Vous avez demandé un compte chez {b}. Encore une étape : choisissez votre mot de "
    "passe ci-dessous et votre compte est prêt.|Une fois votre compte prêt, vous pouvez consulter "
    "l’historique de vos commandes, repasser une commande précédente en un clic et programmer un "
    "rappel pour votre jour habituel.",
}
ACTIVATIE = {
    "nl": "Maak je account aan bij {b}|Hoi,|Leuk dat je erbij bent!|Je hebt bij {b} een account "
    "aangevraagd. Klik op de knop hieronder om je account aan te maken.|Heb je dit niet zelf gedaan? "
    "Dan hoef je niets te doen!|Account aanmaken|Je ontvangt deze e-mail omdat er bij {b} een "
    "account is aangevraagd voor dit e-mailadres.",
    "en": "Create your account with {b}|Hi,|Great to have you with us!|You requested an account "
    "with {b}. Click the button below to create your account.|Didn’t do this yourself? Then you "
    "don’t need to do anything!|Create account|You are receiving this email because an account was "
    "requested with {b} for this email address.",
    "de": "Erstelle dein Konto bei {b}|Hallo,|Schön, dass du dabei bist!|Du hast bei {b} ein Konto "
    "angefragt. Klicke auf den Button unten, um dein Konto zu erstellen.|Warst du das nicht selbst? "
    "Dann musst du nichts tun!|Konto anlegen|Du erhältst diese E-Mail, weil bei {b} ein Konto für "
    "diese E-Mail-Adresse angefragt wurde.",
    "fr": "Créez votre compte chez {b}|Bonjour,|Ravis de vous compter parmi nous !|Vous avez demandé "
    "un compte chez {b}. Cliquez sur le bouton ci-dessous pour créer votre compte.|Ce n’était pas "
    "vous ? Vous n’avez rien à faire !|Créer un compte|Vous recevez cet e-mail parce qu’un compte a "
    "été demandé chez {b} pour cette adresse e-mail.",
}

# Slot (77T024): betaaltermijn | lijstkop | geldigheid wachtwoordlink | uitnodiging | activatie
SLOT = {
    "nl": "Op rekening, 14 dagen betaaltermijn|Wat kun je met je account?|Deze link is {w} uur geldig. "
    'Daarna kun je via "Wachtwoord vergeten" op de webshop een nieuwe link aanvragen.|Deze link is '
    "24 uur geldig. Is hij verlopen, vraag dan een nieuwe aan op de bevestigingspagina van je "
    "bestelling; die link staat in je bestelbevestiging.|Deze link is 24 uur geldig. Is hij "
    "verlopen, vraag dan een nieuwe aan op <a",
    "en": "On account, payment within 14 days|What can you do with your account?|This link is valid "
    "for {w} hours. After that you can request a new link on the webshop via “Forgot your "
    "password?”.|This link is valid for 24 hours. If it has expired, request a new one on the "
    "confirmation page of your order; that link is in your order confirmation.|This link is valid "
    "for 24 hours. If it has expired, request a new one at <a",
    "de": "Auf Rechnung, Zahlungsziel 14 Tage|Was kannst du mit deinem Konto machen?|Dieser Link ist "
    "{w} Stunden gültig. Danach kannst du im Webshop über „Passwort vergessen?“ einen neuen Link "
    "anfordern.|Dieser Link ist 24 Stunden gültig. Ist er abgelaufen, fordere einen neuen auf der "
    "Bestätigungsseite deiner Bestellung an; den Link dazu findest du in deiner "
    "Bestellbestätigung.|Dieser Link ist 24 Stunden gültig. Ist er abgelaufen, fordere einen neuen "
    "an unter <a",
    "fr": "Sur facture, paiement sous 14 jours|Que pouvez-vous faire avec votre compte ?|Ce lien est "
    "valable {w} heures. Ensuite, vous pouvez demander un nouveau lien sur la boutique en ligne via "
    "« Mot de passe oublié ? ».|Ce lien est valable 24 heures. S’il a expiré, demandez-en un "
    "nouveau sur la page de confirmation de votre commande ; ce lien figure dans votre confirmation "
    "de commande.|Ce lien est valable 24 heures. S’il a expiré, demandez-en un nouveau sur <a",
}
MIGRATIE = {
    "nl": "Goed nieuws: {b} werkt vanaf nu met een gloednieuw bestelsysteem.|Wat verandert er?|Je kunt "
    "voortaan bestellen via onze nieuwe webshop:|Je bestelgeschiedenis en facturen vind je daar ook "
    "terug.",
    "en": "Good news: {b} now uses a brand-new ordering system.|What changes?|From now on you can "
    "order through our new webshop:|You will also find your order history and invoices there.",
    "de": "Gute Nachrichten: {b} arbeitet ab jetzt mit einem brandneuen Bestellsystem.|Was ändert "
    "sich?|Ab jetzt kannst du über unseren neuen Webshop bestellen:|Dort findest du auch deine "
    "Bestellhistorie und Rechnungen.",
    "fr": "Bonne nouvelle : {b} utilise désormais un tout nouveau système de commande.|Qu’est-ce qui "
    "change ?|Désormais, vous pouvez commander sur notre nouvelle boutique en ligne :|Vous y "
    "retrouverez aussi l’historique de vos commandes et vos factures.",
}


@override_settings(MAIL_CONTEXT_EMISSION=True)
class AccountmailTaalTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.company_phone = "0612345678"  # contactblok met kop
        self.tenant.save(update_fields=["language_pack", "company_phone"])

    def _laatste(self) -> tuple[str, str]:
        bericht = mail.outbox[-1]
        assert isinstance(bericht, EmailMultiAlternatives)
        return str(bericht.subject), re.sub(r"\s+", " ", str(bericht.alternatives[0][0]))

    def _controleer(self, verwacht: dict[str, str], stuur: object) -> None:
        for taal, regel in verwacht.items():
            onderwerp, *zinnen = regel.format(b=self.tenant.name).split("|")
            with self.subTest(taal=taal):
                mail.outbox.clear()
                # De medewerker of bezoeker werkt in een andere taal; alleen de mailtaal telt.
                with translation.override("de" if taal != "de" else "en"):
                    stuur(taal)  # type: ignore[operator]
                kop, html = self._laatste()
                self.assertEqual(kop, onderwerp)
                for zin in zinnen:
                    self.assertIn(zin, html)
                self.assertIn(f'<html lang="{taal}"', html)

    def test_wachtwoordlink(self) -> None:
        user = User.objects.create_user(username="w@example.com", email="w@example.com")
        klant = Customer.objects.create(tenant=self.tenant, name="Klant Een", email="w@example.com")
        account = CustomerAccount.objects.create(
            user=user, customer=klant, tenant=self.tenant, is_active=True
        )

        def stuur(taal: str) -> None:
            Customer.objects.filter(pk=klant.pk).update(language_preference=taal)
            account.customer.refresh_from_db()
            self.assertTrue(
                send_password_link(account, subject=gettext_noop("Welkom bij %(naam)s"))
            )

        self._controleer(WACHTWOORD, stuur)

    def test_slot_betaaltermijn_en_geldigheid(self) -> None:
        from django.conf import settings

        user = User.objects.create_user(username="s@example.com", email="s@example.com")
        klant = Customer.objects.create(tenant=self.tenant, name="Klant Een", email="s@example.com")
        account = CustomerAccount.objects.create(
            user=user,
            customer=klant,
            tenant=self.tenant,
            is_active=True,
            allows_on_account=True,
            payment_term_days=14,
        )
        self.customer.email = "u@example.com"
        self.customer.save(update_fields=["email"])
        uren = settings.PASSWORD_RESET_TIMEOUT // 3600
        for taal, regel in SLOT.items():
            termijn, lijstkop, wachtwoord, uitnodiging, activatie = regel.format(w=uren).split("|")
            with self.subTest(taal=taal):
                Customer.objects.filter(pk=klant.pk).update(language_preference=taal)
                account.customer.refresh_from_db()
                send_password_link(account, subject=gettext_noop("Welkom bij %(naam)s"))
                html = self._laatste()[1]
                for zin in (termijn, lijstkop, wachtwoord):
                    self.assertIn(zin, html)
                order = Order.objects.create(
                    tenant=self.tenant,
                    customer=self.customer,
                    status="processing",
                    order_date=timezone.now(),
                    total=Decimal("10.00"),
                    language=taal,
                )
                send_consumer_account_invite(order, self.tenant)
                self.assertIn(uitnodiging, self._laatste()[1])
                send_signup_link(self.tenant, "a@example.com", language=taal)
                self.assertIn(activatie, self._laatste()[1])

    def test_migratieblok(self) -> None:
        from django.template.loader import render_to_string

        from notifications.context import build_account_welcome_context
        from notifications.email_queue.render_language import presentatietaal

        user = User.objects.create_user(username="m@example.com", email="m@example.com")
        klant = Customer.objects.create(tenant=self.tenant, name="Klant Een", email="m@example.com")
        account = CustomerAccount.objects.create(
            user=user, customer=klant, tenant=self.tenant, is_active=True
        )
        for taal, regel in MIGRATIE.items():
            with self.subTest(taal=taal), presentatietaal(taal):
                context = build_account_welcome_context(account, "https://x/", is_migration=True)
                html = re.sub(
                    r"\s+", " ", render_to_string("notifications/account_welcome.html", context)
                )
                for zin in regel.format(b=self.tenant.name).split("|"):
                    self.assertIn(zin, html)

    def test_uitnodiging_na_bestelling(self) -> None:
        self.customer.name = "Klant Een"
        self.customer.email = "u@example.com"
        self.customer.save(update_fields=["name", "email"])

        def stuur(taal: str) -> None:
            order = Order.objects.create(
                tenant=self.tenant,
                customer=self.customer,
                status="processing",
                order_date=timezone.now(),
                total=Decimal("10.00"),
                language=taal,
            )
            self.assertTrue(send_consumer_account_invite(order, self.tenant))

        self._controleer(UITNODIGING, stuur)

    def test_activatielink(self) -> None:
        self._controleer(
            ACTIVATIE, lambda taal: send_signup_link(self.tenant, "a@example.com", language=taal)
        )

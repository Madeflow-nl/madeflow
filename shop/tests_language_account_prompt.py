"""Accountprompt na het bestellen in vier talen (tekstbatches 26T006 en 26T007)."""

from __future__ import annotations

from django.template.loader import render_to_string
from django.test import override_settings
from django.utils import translation

from core.test_base import MadeFlowTestCase

EXPECTED = {
    "nl": (
        "Bewaar je bestelling",
        "We sturen een e-mail naar <strong>a&amp;b@test.nl</strong>.",
        "Klik op de link in de mail aan <strong>a&amp;b@test.nl</strong> om je wachtwoord",
        "De link is 24 uur geldig.",
        "Account aanmaken",
    ),
    "en": (
        "Save your order",
        "We will send an email to <strong>a&amp;b@test.nl</strong>.",
        "Click the link in the email to <strong>a&amp;b@test.nl</strong> to choose",
        "The link is valid for 24 hours.",
        "Create account",
    ),
    "de": (
        "Bestellung speichern",
        "Wir schicken eine E-Mail an <strong>a&amp;b@test.nl</strong>.",
        "Klick auf den Link in der E-Mail an <strong>a&amp;b@test.nl</strong>, um dein",
        "Der Link ist 24 Stunden gültig.",
        "Konto anlegen",
    ),
    "fr": (
        "Gardez votre commande",
        "Nous envoyons un e-mail à <strong>a&amp;b@test.nl</strong>.",
        "Cliquez sur le lien dans l’e-mail envoyé à <strong>a&amp;b@test.nl</strong>",
        "Le lien est valable 24 heures.",
        "Créer un compte",
    ),
}
WITHOUT_EMAIL = {
    "nl": "We sturen een e-mail naar het adres van deze bestelling.",
    "en": "We will send an email to the address used for this order.",
    "de": "Wir schicken eine E-Mail an die Adresse dieser Bestellung.",
    "fr": "Nous envoyons un e-mail à l’adresse de cette commande.",
}


@override_settings(ROOT_URLCONF="shop.urls")
class AccountPromptLanguageTests(MadeFlowTestCase):
    def render(self, language: str, email: str) -> str:
        context = {"has_account": False, "account_email": email, "create_account_url": "/x/"}
        with translation.override(language):
            html = render_to_string("webshop/_account_prompt.html", context)
        return " ".join(html.split())

    def test_prompt_follows_language_and_escapes_the_address(self) -> None:
        for language, texts in EXPECTED.items():
            with self.subTest(language=language):
                html = self.render(language, "a&b@test.nl")
                for text in texts:
                    self.assertIn(text, html)
                self.assertNotIn("<strong>a&b@test.nl</strong>", html)

    def test_without_address_uses_the_order_address_sentence(self) -> None:
        for language, text in WITHOUT_EMAIL.items():
            with self.subTest(language=language):
                html = self.render(language, "")
                self.assertIn(text, html)
                # Alleen de bestaand-account-kaart (buiten deze batch) heeft een lege strong.
                self.assertEqual(html.count("<strong></strong>"), 1)


BONUS = {
    # (dagen, bezorgen) -> verwacht stuk per taal; NL is de oude tekst woordelijk.
    (0, True): {
        "nl": "wijzigen, op de dag dat je bezorgd wordt voor 18:00 uur.",
        "en": "on your delivery day until 18:00.",
        "de": "am Liefertag bis 18:00 Uhr.",
        "fr": "le jour de la livraison jusqu’à 18:00.",
    },
    (0, False): {
        "nl": "wijzigen, op de dag dat je afhaalt voor 18:00 uur.",
        "en": "on your collection day until 18:00.",
        "de": "am Abholtag bis 18:00 Uhr.",
        "fr": "le jour du retrait jusqu’à 18:00.",
    },
    (1, True): {
        "nl": "wijzigen, de dag voor je bezorgdag voor 18:00 uur.",
        "en": "until 18:00 on the day before your delivery day.",
        "de": "bis 18:00 Uhr am Tag vor deinem Liefertag.",
        "fr": "jusqu’à 18:00 la veille de la livraison.",
    },
    (1, False): {
        "nl": "wijzigen, de dag voor je afhaaldag voor 18:00 uur.",
        "en": "until 18:00 on the day before your collection day.",
        "de": "bis 18:00 Uhr am Tag vor deinem Abholtag.",
        "fr": "jusqu’à 18:00 la veille du retrait.",
    },
    (3, True): {
        "nl": "wijzigen, 3 dagen voor je bezorgdag voor 18:00 uur.",
        "en": "until 18:00, 3 days before your delivery day.",
        "de": "bis 18:00 Uhr, 3 Tage vor deinem Liefertag.",
        "fr": "jusqu’à 18:00, 3 jours avant la livraison.",
    },
    (3, False): {
        "nl": "wijzigen, 3 dagen voor je afhaaldag voor 18:00 uur.",
        "en": "until 18:00, 3 days before your collection day.",
        "de": "bis 18:00 Uhr, 3 Tage vor deinem Abholtag.",
        "fr": "jusqu’à 18:00, 3 jours avant le retrait.",
    },
}
REST = {
    "nl": (
        "Heb je al een account met <strong>a&amp;b@test.nl</strong>?",
        ">Log hier in</a>.",
        "Geen mail ontvangen? Kijk ook even in je spam-map.",
        "Er ging iets mis. Probeer het later opnieuw.",
    ),
    "en": (
        "Already have an account with <strong>a&amp;b@test.nl</strong>?",
        ">Log in here</a>.",
        "No email received? Please also check your spam folder.",
        "Something went wrong. Please try again later.",
    ),
    "de": (
        "Hast du schon ein Konto mit <strong>a&amp;b@test.nl</strong>?",
        ">Hier anmelden</a>.",
        "Keine Mail bekommen? Schau auch in deinen Spam-Ordner.",
        "Etwas ist schiefgelaufen. Versuch es später noch einmal.",
    ),
    "fr": (
        # De harde spatie vóór "?" wordt door de witruimte-normalisatie een gewone spatie.
        "Vous avez déjà un compte avec <strong>a&amp;b@test.nl</strong> ?",
        ">Connectez-vous ici</a>.",
        "Vous n’avez pas reçu d’e-mail ? Vérifiez aussi votre dossier de spam.",
        "Une erreur s’est produite. Veuillez réessayer plus tard.",
    ),
}


@override_settings(ROOT_URLCONF="shop.urls")
class AccountPromptRestLanguageTests(MadeFlowTestCase):
    """Bestaand-account-kaart, spamzin, JS-fouten en bonuszin (26T007)."""

    def render(self, language: str, cutoff: dict[str, object] | None = None) -> str:
        context = {
            "has_account": False,
            "account_email": "a&b@test.nl",
            "create_account_url": "/x/",
            "cutoff": cutoff,
        }
        with translation.override(language):
            html = render_to_string("webshop/_account_prompt.html", context)
        return " ".join(html.split())

    def test_bonus_sentence_is_one_whole_sentence_per_case(self) -> None:
        for (days, delivery), texts in BONUS.items():
            cutoff = {"days": days, "time": "18:00", "delivery": delivery}
            for language, text in texts.items():
                with self.subTest(days=days, delivery=delivery, language=language):
                    html = self.render(language, cutoff)
                    self.assertIn(text, html)
                    if language != "nl":
                        self.assertNotIn("je kunt deze bestelling", html)
        self.assertNotIn("Bonus", self.render("en"))

    def test_existing_account_spam_and_script_errors_follow_language(self) -> None:
        for language, texts in REST.items():
            with self.subTest(language=language):
                html = self.render(language)
                for text in texts:
                    self.assertIn(text, html)
                self.assertNotIn("<strong>a&b@test.nl</strong>", html)

    def test_cutoff_parts_follow_tenant_and_fulfilment(self) -> None:
        # De mailzinnen staan sinds 73T004/73T005 in emails/components/_wijzig_deadline.html.
        from datetime import time

        from notifications.context._helpers import _get_cutoff_parts
        from orders.models import Order

        self.tenant.cutoff_time = time(18, 0)
        for days, delivery in ((0, False), (0, True), (1, False), (3, True)):
            self.tenant.order_cutoff_days = days
            order = Order(fulfilment_type="delivery" if delivery else "pickup")
            with self.subTest(days=days, delivery=delivery), translation.override("fr"):
                self.assertEqual(
                    _get_cutoff_parts(order, self.tenant),
                    {"days": days, "time": "18:00", "delivery": delivery},
                )
        self.tenant.cutoff_time = None
        self.assertIsNone(_get_cutoff_parts(Order(), self.tenant))

"""QR-bedankpagina van de kassa in vier talen (BO02T008, BO02T009)."""

from __future__ import annotations

from datetime import time
from typing import Any
from uuid import uuid4

from django.conf import settings
from django.test import override_settings

from branding.models import BrandKit
from kassa.tests_thanks import ThanksPageTestsBase

BETAALD = {
    "nl": [
        "Bedankt voor je betaling",
        ">Betaald<",
        "Afhalen: ",
        "vanaf ",
        ">Btw<",
        "Blij met je aankoop?",
        "Laat een review achter",
        "Je kunt dit scherm sluiten.",
        "Bon {nr}",
        "Bon per e-mail ontvangen?",
        'placeholder="jouw@email.nl"',
        ">Mail mijn bon<",
    ],
    "en": [
        "Thank you for your payment",
        ">Paid<",
        "Collection: ",
        "from ",
        ">VAT<",
        "Happy with your purchase?",
        "Leave a review",
        "You can close this screen.",
        "Receipt {nr}",
        "Receive your receipt by email?",
        'placeholder="you@example.com"',
        ">Email my receipt<",
    ],
    "de": [
        "Danke für deine Zahlung",
        ">Bezahlt<",
        "Abholung: ",
        "ab ",
        ">MwSt.<",
        "Zufrieden mit deinem Einkauf?",
        "Hinterlasse eine Bewertung",
        "Du kannst diesen Bildschirm schließen.",
        "Bon {nr}",
        "Bon per E-Mail erhalten?",
        'placeholder="du@beispiel.de"',
        ">Bon per E-Mail senden<",
    ],
    "fr": [
        "Merci pour votre paiement",
        ">Payé<",
        "Retrait : ",
        "à partir de ",
        ">TVA<",
        "Satisfait de votre achat ?",
        "Laissez un avis",
        "Vous pouvez fermer cet écran.",
        "Ticket {nr}",
        "Recevoir votre ticket par e-mail ?",
        'placeholder="vous@exemple.fr"',
        ">Envoyer mon ticket<",
    ],
}
WACHTEN = {
    "nl": [
        "Je betaling wordt verwerkt…",
        "Deze pagina ververst vanzelf zodra de betaling binnen is.",
    ],
    "en": [
        "Your payment is being processed…",
        "This page refreshes by itself as soon as the payment has come in.",
    ],
    "de": [
        "Deine Zahlung wird verarbeitet…",
        "Diese Seite aktualisiert sich automatisch, sobald die Zahlung eingegangen ist.",
    ],
    "fr": [
        "Votre paiement est en cours de traitement…",
        "Cette page s’actualise automatiquement dès que le paiement est reçu.",
    ],
}
LANG_WACHTEN = {
    "nl": "Het duurt langer dan verwacht. Vraag het even aan de medewerker.",
    "en": "It is taking longer than expected. Please ask a member of staff.",
    "de": "Es dauert länger als erwartet. Frag bitte kurz bei einer Mitarbeiterin oder einem Mitarbeiter nach.",
    "fr": "Cela prend plus de temps que prévu. Demandez au personnel.",
}
MISLUKT = {
    "nl": [
        "Betaling niet gelukt",
        "Vraag aan de kassa om een nieuwe QR-code, of probeer het opnieuw.",
    ],
    "en": ["Payment unsuccessful", "Ask at the till for a new QR code, or try again."],
    "de": [
        "Zahlung nicht erfolgreich",
        "Bitte an der Kasse um einen neuen QR-Code oder versuche es noch einmal.",
    ],
    "fr": ["Le paiement n’a pas abouti", "Demandez un nouveau code QR à la caisse, ou réessayez."],
}
ONGELDIG = {
    "nl": [
        "Deze link is niet (meer) geldig",
        "Vraag aan de kassa om een nieuwe QR-code, of neem contact op met de bakkerij.",
    ],
    "en": [
        "This link is no longer valid",
        "Ask at the till for a new QR code, or contact the bakery.",
    ],
    "de": [
        "Dieser Link ist nicht (mehr) gültig",
        "Bitte an der Kasse um einen neuen QR-Code oder wende dich an die Bäckerei.",
    ],
    "fr": [
        "Ce lien n’est plus valide",
        "Demandez un nouveau code QR à la caisse, ou contactez la boulangerie.",
    ],
}
BEDANKT = {
    "nl": ["Bedankt!", "Je betaling is ontvangen door {naam}. Je kunt dit scherm sluiten."],
    "en": ["Thank you!", "Your payment has been received by {naam}. You can close this screen."],
    "de": [
        "Danke!",
        "Deine Zahlung ist bei {naam} eingegangen. Du kannst diesen Bildschirm schließen.",
    ],
    "fr": ["Merci !", "Votre paiement a bien été reçu par {naam}. Vous pouvez fermer cet écran."],
}


@override_settings(ALLOWED_HOSTS=["*"])
class BedanktLanguageTests(ThanksPageTestsBase):
    def pagina(self, taal: str, pad: str) -> tuple[int, str]:
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        self.web.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
        response = self.web.get(pad, HTTP_HOST=self.kassa_host)
        return response.status_code, " ".join(response.content.decode().split())

    def controleer(self, pagina: dict[str, list[str]], taal: str, html: str, nr: str = "") -> None:
        self.assertIn(f'<html lang="{taal}">', html)
        for tekst in pagina[taal]:
            self.assertIn(tekst.format(nr=nr) if "{nr}" in tekst else tekst, html)
        if taal != "nl":
            for tekst in pagina["nl"]:
                if tekst in pagina[taal]:
                    continue
                self.assertNotIn(tekst.format(nr=nr) if "{nr}" in tekst else tekst, html)

    def test_bon_per_mail_verstuurd_in_vier_talen(self) -> None:
        order = self._order(fulfilment_type="pickup")
        order.receipt_email = "klant@example.com"
        order.save(update_fields=["receipt_email"])
        online = {
            "nl": "Online betaling",
            "en": "Online payment",
            "de": "Online-Zahlung",
            "fr": "Paiement en ligne",
        }
        verwacht = {
            "nl": "Je ontvangt de bon in je mailbox (klant@example.com)",
            "en": "You will receive your receipt in your inbox (klant@example.com)",
            "de": "Du erhältst den Bon in deinem Postfach (klant@example.com)",
            "fr": "Vous recevrez votre ticket dans votre boîte mail (klant@example.com)",
        }
        for taal, tekst in verwacht.items():
            status, html = self.pagina(taal, f"/betaald/{order.tracking_token}/")
            with self.subTest(taal=taal):
                self.assertIn(tekst, html)
                if taal != "nl":
                    self.assertNotIn(verwacht["nl"], html)

    def test_betaald_in_vier_talen(self) -> None:
        order = self._order(fulfilment_type="pickup")
        order.pickup_time_start = time(9, 30)
        order.save(update_fields=["pickup_time_start"])
        brandkit = BrandKit.load(self.tenant)
        brandkit.review_url = "https://example.com/review"
        brandkit.save()
        for taal in BETAALD:
            status, html = self.pagina(taal, f"/betaald/{order.tracking_token}/")
            self.assertEqual(status, 200)
            with self.subTest(taal=taal):
                self.controleer(BETAALD, taal, html, nr=order.order_number or "")

    def test_betaling_wordt_verwerkt_in_vier_talen(self) -> None:
        order = self._order(payment_status="pending")
        slow = self._order(payment_status="pending", payment_created_ago_seconds=180)
        for taal in WACHTEN:
            with self.subTest(taal=taal):
                status, html = self.pagina(taal, f"/betaald/{order.tracking_token}/")
                self.controleer(WACHTEN, taal, html)
                status, html = self.pagina(taal, f"/betaald/{slow.tracking_token}/")
                self.assertIn(LANG_WACHTEN[taal], html)

    def test_mislukt_in_vier_talen(self) -> None:
        order = self._order(payment_status="failed")
        for taal in MISLUKT:
            status, html = self.pagina(taal, f"/betaald/{order.tracking_token}/")
            with self.subTest(taal=taal):
                self.controleer(MISLUKT, taal, html)

    def test_onbekende_link_in_vier_talen(self) -> None:
        for taal in ONGELDIG:
            status, html = self.pagina(taal, f"/betaald/{uuid4()}/")
            self.assertEqual(status, 404)
            with self.subTest(taal=taal):
                self.controleer(ONGELDIG, taal, html)

    def test_bedankt_zonder_token_in_vier_talen(self) -> None:
        for taal in BEDANKT:
            status, html = self.pagina(taal, "/betaald/")
            with self.subTest(taal=taal):
                self.assertIn(f'<html lang="{taal}">', html)
                for tekst in BEDANKT[taal]:
                    self.assertIn(tekst.format(naam=self.tenant.name), html)
                if taal != "nl":
                    self.assertNotIn("Je kunt dit scherm sluiten.", html)

    def test_betaalwijze_in_vier_talen(self) -> None:
        """Merknamen blijven; Creditcard volgt de taal; mollie zonder methode is Online betaling."""
        from types import SimpleNamespace

        from django.utils.translation import override

        from kassa.services.thanks import _method_label

        online = {
            "nl": "Online betaling",
            "en": "Online payment",
            "de": "Online-Zahlung",
            "fr": "Paiement en ligne",
        }
        verwacht = {
            "creditcard": {
                "nl": "Creditcard",
                "en": "Credit card",
                "de": "Kreditkarte",
                "fr": "Carte de crédit",
            },
            "mollie": online,
            "": online,
            "ideal": {"nl": "iDEAL", "en": "iDEAL", "de": "iDEAL", "fr": "iDEAL"},
            "bancontact": {t: "Bancontact" for t in ("nl", "en", "de", "fr")},
        }
        for methode, per_taal in verwacht.items():
            for taal, tekst in per_taal.items():
                with override(taal), self.subTest(methode=methode, taal=taal):
                    betaling: Any = SimpleNamespace(method=methode)
                    self.assertEqual(_method_label(betaling), tekst)

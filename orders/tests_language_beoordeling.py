"""Bedankpagina na een beoordeling in vier talen (tekstbatch 81T014)."""

from __future__ import annotations

import re
from typing import Any

from django.conf import settings

from orders.tests_review_thank_you import ReviewThankYouTestCase

POSITIEF = {
    "nl": ("<title>Bedankt,", ">Dankjewel voor je beoordeling!</h1>"),
    "en": (
        "<title>Thank you,",
        ">Thank you for your rating!</h1>",
        "Back to the shop",
    ),
    "de": (">Danke für deine Bewertung!</h1>", "Teile deine Erfahrung auf Google"),
    "fr": (">Merci pour votre note !</h1>", "Ravis que vous soyez satisfait !"),
}
KLACHT = {
    "nl": (
        ">Dat vinden we jammer</h1>",
        "Wil je ons vertellen wat er beter kan?",
        "Verstuur feedback",
    ),
    "en": (">We’re sorry to hear that</h1>", 'placeholder="Tell us what could be better..."'),
    "de": (">Das tut uns leid</h1>", ">Feedback senden</button>"),
    "fr": (">Nous en sommes désolés</h1>", "Voulez-vous nous dire ce qui pourrait être amélioré ?"),
}
DRIE_STERREN = {
    "nl": ">Dank je voor je eerlijke oordeel</h1>",
    "de": ">Danke für deine ehrliche Meinung</h1>",
    "fr": "Selon vous, qu’est-ce qui aurait pu être mieux ?",
}


def _plat(html: str) -> str:
    html = " ".join(html.split())
    return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))


class BeoordelingTalenTests(ReviewThankYouTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.google_place_id = "ChIJ-test"
        self.tenant.save()

    def _get(self, sterren: int, taal: str) -> str:
        from products.models import ProductRating

        ProductRating.objects.filter(order=self.order).delete()
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
        response: Any = self.client.get(
            f"{self.rate_url}?product={self.product.pk}&stars={sterren}"
        )
        self.assertEqual(response.status_code, 200)
        return _plat(response.content.decode())

    def test_positief_in_vier_talen(self) -> None:
        for taal, regels in POSITIEF.items():
            html = self._get(5, taal)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)

    def test_klacht_in_vier_talen(self) -> None:
        for taal, regels in KLACHT.items():
            html = self._get(1, taal)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
        for taal, regel in DRIE_STERREN.items():
            with self.subTest(taal=taal, sterren=3):
                self.assertIn(regel, self._get(3, taal))

    def test_na_feedback_in_het_duits(self) -> None:
        self._get(1, "de")
        from products.models import ProductRating

        rating = ProductRating.objects.get(order=self.order)
        response: Any = self.client.post(
            self.feedback_url, {"rating_id": rating.pk, "feedback": "Te zout"}
        )
        html = _plat(response.content.decode())
        self.assertIn(">Danke für dein Feedback!</h1>", html)
        self.assertIn("Wir nehmen deine Anmerkung mit", html)

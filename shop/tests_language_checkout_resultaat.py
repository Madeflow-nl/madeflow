"""Doorstuur- en bedankstaat na het plaatsen van een bestelling in vier talen (tekstbatch 49T026)."""

from __future__ import annotations

import re

from django.template.loader import render_to_string
from django.test import SimpleTestCase, override_settings
from django.utils import translation

BRON = "webshop/checkout/_success_states.html"
VERWACHT = {
    "nl": (
        "<h1>Even geduld...</h1>",
        "<p>Je wordt doorgestuurd naar de betaalpagina.</p>",
        "<h1>Bestelling geplaatst!</h1>",
        "<p>Bedankt voor je bestelling.</p>",
        "<p>Je ontvangt een bevestiging per e-mail.</p>",
        'class="btn-order">Terug naar producten</a>',
    ),
    "en": (
        "<h1>One moment...</h1>",
        "<p>You are being taken to the payment page.</p>",
        "<h1>Order placed!</h1>",
        "<p>Thank you for your order.</p>",
        "<p>You will receive a confirmation by email.</p>",
        'class="btn-order">Back to products</a>',
    ),
    "de": (
        "<p>Du wirst zur Zahlungsseite weitergeleitet.</p>",
        "<h1>Bestellung aufgegeben!</h1>",
        "<p>Danke für deine Bestellung.</p>",
        "<p>Du erhältst eine Bestätigung per E-Mail.</p>",
        'class="btn-order">Zurück zu den Produkten</a>',
    ),
    "fr": (
        "<p>Vous allez être redirigé vers la page de paiement.</p>",
        "<h1>Commande passée !</h1>",
        "<p>Merci pour votre commande.</p>",
        "<p>Vous recevrez une confirmation par e-mail.</p>",
        'class="btn-order">Retour aux produits</a>',
    ),
}


def _html(taal: str) -> str:
    with translation.override(taal):
        html = render_to_string(BRON, {})
    return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))


@override_settings(ROOT_URLCONF="shop.urls")
class CheckoutResultaatTalenTests(SimpleTestCase):
    def test_doorstuur_en_bedankstaat_in_vier_talen_nl_woordelijk(self) -> None:
        for taal, regels in VERWACHT.items():
            html = _html(taal)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)

    def test_servermelding_en_ordernummer_blijven_dynamisch(self) -> None:
        html = _html("fr")
        self.assertIn('x-text="orderResult.payment_error"', html)
        self.assertIn('x-text="orderResult.order_number"', html)

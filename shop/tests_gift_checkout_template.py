"""Cadeaucode in de gewone checkout: markup en scriptvolgorde (specs 28-30).

Gedrag (quote, race, EUR 0, idempotency) borgt tests-browser/unit/checkout-gift.spec.js;
hier alleen dat de productietemplate de gedeelde state echt laadt en gebruikt.
"""

from __future__ import annotations

from django.test import Client, override_settings

from core.test_base import MadeFlowTestCase


@override_settings(ALLOWED_HOSTS=["*"])
class GiftCheckoutTemplateTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "test.localhost"
        self.tenant.save()
        response = Client().get("/bestellen/", HTTP_HOST="test.localhost")
        self.assertEqual(response.status_code, 200)
        self.html = response.content.decode()

    def test_scripts_load_in_dependency_order(self) -> None:
        order = [
            "js/webshop/checkout-gift-state.js",
            "js/webshop/checkout-payment-label.js",
            "js/webshop/checkout-drawer.js",
            "js/webshop/turnstile-retry.js",
            "js/webshop/checkout-submit-payload.js",
            "js/webshop/checkout-submit-result.js",
            "js/webshop/checkout-validation.js",
            "js/webshop/checkout.js",
        ]
        positions = [self.html.index(name) for name in order]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("webshop/css/pages/_checkout-gift.css", self.html)

    def test_code_field_has_label_error_link_and_live_status(self) -> None:
        self.assertIn("Heb je een cadeaucode?", self.html)
        self.assertIn(
            '<label class="field-label" for="gift-code-input">Cadeaucode</label>', self.html
        )
        self.assertIn("'gift-code-error'", self.html)
        self.assertIn('aria-live="polite"', self.html)
        self.assertIn('@click="applyGift()"', self.html)
        self.assertIn('@click="removeGift()"', self.html)

    def test_free_line_in_summary_and_drawer(self) -> None:
        self.assertEqual(self.html.count("gift-cart-line"), 2)
        self.assertIn('class="sidebar-item gift-cart-line"', self.html)
        self.assertIn('class="cart-drawer-item gift-cart-line"', self.html)
        # Vaste regel: geen aantalknoppen, wel verwijderen (checkout stuurt bij lege mand terug).
        self.assertIn("$store.gift.remove(); $dispatch('gift-removed')", self.html)
        self.assertIn('@gift-removed.window="removeGift()"', self.html)

    def test_zero_total_hides_payment_and_blocks_while_quoting(self) -> None:
        self.assertIn("Je hoeft niets te betalen.", self.html)
        self.assertIn("paymentMethod === 'mollie' && !giftFree", self.html)
        # Elke bestelknop wacht op een geldige quote.
        self.assertEqual(self.html.count("noPaymentMethods || giftBusy"), 3)
        self.assertIn("items.length > 0 || giftActive", self.html)
        # Knoptekst uit de getter knopTekst (checkout-drawer.js, 49T013): giftFree geeft
        # "Bestel mijn broodje" (browser-unit checkout-onderbalk-talen).
        self.assertIn('x-text="knopTekst"', self.html)

    def test_no_recurring_or_delivery_choice_with_gift(self) -> None:
        self.assertIn("!isBoeking && !giftActive", self.html)
        # promoLinkPost is nooit waar met een cadeaubroodje (checkout-promo-cadeau.js, only()).
        self.assertIn("!preselected && !isBoeking && !(giftActive && !promoLinkPost)", self.html)

    def test_no_newsletter_opt_in_on_checkout(self) -> None:
        # Fail-closed: geen opt-in via een ingetikte code (geen mailboxbewijs).
        self.assertNotIn("nieuwsbrief", self.html.lower())

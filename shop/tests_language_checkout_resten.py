"""Resten van mand en checkout in vier talen (tekstbatch 49T033)."""

from __future__ import annotations

import gettext
from pathlib import Path

from django.conf import settings
from django.template.loader import render_to_string
from django.test import SimpleTestCase
from django.utils import translation

from api.serializers.webshop_postcode import PostcodeQuerySerializer

JS = Path(settings.BASE_DIR) / "static/js/webshop"
JS_VERWACHT = {
    "Hier staat je mandje": (
        "Your basket is here",
        "Hier ist dein Warenkorb",
        "Votre panier se trouve ici",
    ),
    "Begrepen": ("Got it", "Verstanden", "Compris"),
    "We weten niet zeker of je bestelling is aangekomen. Probeer het nog eens, dan plaatsen we "
    "hem niet dubbel.": (
        "We’re not sure whether your order came through. Please try again; we won’t place it twice.",
        "Wir wissen nicht sicher, ob deine Bestellung angekommen ist. Versuch es noch einmal, wir "
        "legen sie nicht doppelt an.",
        "Nous ne savons pas si votre commande nous est parvenue. Réessayez : nous ne "
        "l’enregistrerons pas deux fois.",
    ),
}
UPSELL = {
    "nl": ("Lekker voor bij de koffie?", "Toevoegen"),
    "en": ("Something nice with your coffee?", "Add"),
    "de": ("Etwas Leckeres zum Kaffee?", "Hinzufügen"),
    "fr": ("Une douceur avec votre café ?", "Ajouter"),
}
POSTCODE = {
    "nl": "Vul een Nederlandse postcode in, zoals 1234 AB.",
    "en": "Enter a Dutch postcode, such as 1234 AB.",
    "de": "Gib eine niederländische Postleitzahl ein, zum Beispiel 1234 AB.",
    "fr": "Indiquez un code postal néerlandais, par exemple 1234 AB.",
}


def _catalogus(taal: str) -> gettext.GNUTranslations:
    return gettext.translation(
        "djangojs", localedir=Path(settings.BASE_DIR) / "locale", languages=[taal]
    )


class CheckoutRestenTalenTests(SimpleTestCase):
    def test_js_catalogus_in_vier_talen_nl_woordelijk(self) -> None:
        for index, taal in enumerate(("en", "de", "fr")):
            catalogus = _catalogus(taal)
            for msgid, vertalingen in JS_VERWACHT.items():
                with self.subTest(taal=taal, msgid=msgid):
                    self.assertEqual(catalogus.gettext(msgid), vertalingen[index])
        nl = _catalogus("nl")
        for msgid in JS_VERWACHT:
            self.assertEqual(nl.gettext(msgid), msgid)

    def test_upsell_en_straatfout_in_vier_talen(self) -> None:
        for taal, (kop, knop) in UPSELL.items():
            with self.subTest(taal=taal), translation.override(taal):
                html = render_to_string(
                    "webshop/includes/_checkout_upsell.html", {"upsell_products": "[]"}
                )
                self.assertIn(f'<p class="upsell-title">{kop}</p>', html)
                self.assertIn(f'aria-label="{knop}"', html)
        with translation.override("de"):
            html = render_to_string("webshop/checkout/_adres_post.html", {})
        self.assertIn("? 'Gib deine Straße ein' : ''", html)

    def test_postcodefout_in_vier_talen(self) -> None:
        for taal, zin in POSTCODE.items():
            with self.subTest(taal=taal), translation.override(taal):
                s = PostcodeQuerySerializer(data={"postcode": "abc", "huisnummer": 1})
                self.assertFalse(s.is_valid())
                self.assertEqual(str(s.errors["postcode"][0]), zin)

    def test_bron_zonder_vaste_nl_tekst(self) -> None:
        checkout = (JS / "checkout.js").read_text(encoding="utf-8")
        self.assertIn("CheckoutSubmitResult.onbekendMessage()", checkout)
        self.assertNotIn("'We weten niet zeker", checkout)
        uitleg = (JS / "mandje-uitleg.js").read_text(encoding="utf-8")
        self.assertIn("gettext('Begrepen')", uitleg)

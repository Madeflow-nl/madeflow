"""Meldingen van het ophaalpunt en het contactformulier in vier talen (tekstbatch 49T036)."""

from __future__ import annotations

import gettext
from pathlib import Path
from typing import Any
from unittest.mock import patch

from django.conf import settings
from django.contrib.messages import get_messages
from django.test import SimpleTestCase, override_settings
from django.utils import translation

from core.test_base import MadeFlowTestCase
from shop.forms import ContactBerichtForm

JS = Path(settings.BASE_DIR) / "static/js/webshop/selfservice_pickup.js"
JS_VERWACHT = {
    "%(naam)s toegevoegd": ("%(naam)s added", "%(naam)s hinzugefügt", "%(naam)s ajouté"),
    "Afrekenen lukte niet. Probeer het opnieuw.": (
        "Checkout didn’t work. Please try again.",
        "Bezahlen hat nicht geklappt. Versuch es noch einmal.",
        "Le paiement n’a pas fonctionné. Veuillez réessayer.",
    ),
}
PLACEHOLDERS = {
    "nl": ("Je naam", "Je e-mailadres", "Waar kunnen we je mee helpen?"),
    "en": ("Your name", "Your email address", "How can we help you?"),
    "de": ("Wobei können wir dir helfen?",),
    "fr": ("Comment pouvons-nous vous aider ?",),
}


class OphaalpuntMeldingenTests(SimpleTestCase):
    def test_js_meldingen_via_de_catalogus(self) -> None:
        bron = JS.read_text(encoding="utf-8")
        for index, taal in enumerate(("en", "de", "fr")):
            catalogus = gettext.translation(
                "djangojs", localedir=Path(settings.BASE_DIR) / "locale", languages=[taal]
            )
            for msgid, vertalingen in JS_VERWACHT.items():
                with self.subTest(taal=taal, msgid=msgid):
                    self.assertIn(f"gettext('{msgid}')", bron)
                    self.assertEqual(catalogus.gettext(msgid), vertalingen[index])
        self.assertNotIn("' toegevoegd'", bron)

    def test_serverfout_in_de_requesttaal(self) -> None:
        from shop.views import selfservice_pickup

        bron = Path(selfservice_pickup.__file__).read_text(encoding="utf-8")
        self.assertIn('gettext("Afrekenen kon niet gestart worden. Probeer het opnieuw.")', bron)
        with translation.override("de"):
            self.assertEqual(
                translation.gettext("Afrekenen kon niet gestart worden. Probeer het opnieuw."),
                "Der Bezahlvorgang konnte nicht gestartet werden. Versuch es noch einmal.",
            )


class ContactformulierTalenTests(MadeFlowTestCase):
    def test_placeholders_in_vier_talen(self) -> None:
        for taal, teksten in PLACEHOLDERS.items():
            with self.subTest(taal=taal), translation.override(taal):
                html = str(ContactBerichtForm(tenant=self.tenant))
                for tekst in teksten:
                    self.assertIn(f'placeholder="{tekst}"', html)

    @override_settings(ROOT_URLCONF="shop.urls")
    def test_bevestiging_na_versturen_in_het_frans(self) -> None:
        self.tenant.notification_email = "bakker@voorbeeld.nl"
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = "fr"
        with patch("shop.services.contact.send_email", return_value=True):
            response: Any = self.client.post(
                "/contact/versturen/",
                {"naam": "Marie", "email": "marie@voorbeeld.nl", "bericht": "Bonjour"},
            )
        meldingen = [str(m) for m in get_messages(response.wsgi_request)]
        self.assertEqual(meldingen, ["Merci, votre message a été envoyé."])

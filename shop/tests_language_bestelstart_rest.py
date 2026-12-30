"""Resten van de startpagina bestellen in vier talen (tekstbatch 49T024)."""

from __future__ import annotations

import re

from django.conf import settings
from django.core.cache import cache
from django.template.loader import render_to_string
from django.test import Client, SimpleTestCase, override_settings
from django.utils import translation

from core.test_base import TwoTenantTestCase

VERWACHT = {
    "nl": (
        "<title>Online bestellen | ",
        'alt="Een broodje met een gouden strik"',
        ">Je cadeautje zit in je mandje<",
        ">Kies hieronder waar en wanneer je je cadeautje komt ophalen.<",
        "'Je cadeaubroodje staat niet meer in je mandje. ' + $store.gift.notice",
        '@click="$store.gift.dismiss()">Sluiten<',
    ),
    "en": (
        "<title>Order online | ",
        'alt="A bread roll with a golden bow"',
        ">Your gift is in your basket<",
        ">Choose below where and when you will collect your gift.<",
        "'Your gift bread is no longer in your basket. ' + $store.gift.notice",
        '@click="$store.gift.dismiss()">Close<',
    ),
    "de": (
        "<title>Online bestellen | ",
        ">Dein Geschenk liegt in deinem Warenkorb<",
        ">Wähle unten, wo und wann du dein Geschenk abholst.<",
    ),
    "fr": (
        "<title>Commander en ligne | ",
        ">Votre cadeau est dans votre panier<",
        "'Votre petit pain cadeau n’est plus dans votre panier. ' + $store.gift.notice",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class BestelstartRestTalenTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        cache.clear()

    def html(self, taal: str) -> str:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
        response = client.get("/bestellen/start/", HTTP_HOST=self.TENANT_DOMAIN, follow=True)
        self.assertEqual(response.status_code, 200)
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", response.content.decode()))

    def test_titel_en_cadeaumeldingen_in_vier_talen_nl_woordelijk(self) -> None:
        for taal, regels in VERWACHT.items():
            html = self.html(taal)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)


class KalenderExtraTests(SimpleTestCase):
    def test_extra_label_via_catalogus(self) -> None:
        for taal in ("nl", "en", "de", "fr"):
            with self.subTest(taal=taal), translation.override(taal):
                html = render_to_string("webshop/checkout/_calendar.html", {})
                self.assertIn("x-cloak>extra</span>", html)
                self.assertEqual(translation.pgettext("kalender", "extra"), "extra")

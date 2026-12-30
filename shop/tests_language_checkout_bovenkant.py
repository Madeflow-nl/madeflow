"""Bovenkant van het checkoutformulier in vier talen (tekstbatch 49T005)."""

from __future__ import annotations

import re

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings

from core.test_base import TwoTenantTestCase

REGELS = {
    "nl": (
        "Verder winkelen</a>",
        '<span x-text="stepOneLabel">Afhalen</span>',
        '<p class="section-label">Afhalen of bezorgen</p>',
        'x-text="locationLabel">Afhaallocatie</p>',
        '<option value="" disabled selected>Kies een afhaallocatie</option>',
        'x-text="dateLabel">Afhaaldatum</p>',
        '<p class="section-label">Afhaaltijd</p>',
        '<p class="slot-sublabel">Kies een tijdsblok</p>',
        'x-show="slot.is_full">vol</span>',
        'dateLocked = false">Wijzig</button>',
        'x-text="summaryTitle">Je bestelling</p>',
        "Neem contact met ons op, dan zoeken we samen een datum.",
    ),
    "en": (
        "Continue shopping</a>",
        '<span x-text="stepOneLabel">Collection</span>',
        '<p class="section-label">Collection or delivery</p>',
        'x-text="locationLabel">Collection point</p>',
        '<option value="" disabled selected>Choose a collection point</option>',
        'x-text="dateLabel">Collection date</p>',
        '<p class="section-label">Collection time</p>',
        '<p class="slot-sublabel">Choose a time slot</p>',
        'x-show="slot.is_full">full</span>',
        'dateLocked = false">Change</button>',
        'x-text="summaryTitle">Your order</p>',
        "Get in touch and we will find a date together.",
    ),
    "de": (
        '<span x-text="stepOneLabel">Abholung</span>',
        '<p class="section-label">Abholung oder Lieferung</p>',
        'x-text="fulfilmentSummaryLabel">Abholung</p>',
    ),
    "fr": (
        '<span x-text="stepOneLabel">Retrait</span>',
        '<p class="slot-sublabel">Choisissez un créneau</p>',
        'x-text="summaryTitle">Votre commande</p>',
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class CheckoutBovenkantLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.fulfilment_mode = "pickup_and_delivery"
        self.tenant.save()
        cache.clear()

    def html(self, language: str) -> str:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = client.get("/bestellen/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        html = " ".join(response.content.decode().split())
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))

    def test_vaste_teksten_volgen_de_taal(self) -> None:
        for language, regels in REGELS.items():
            with self.subTest(language=language):
                html = self.html(language)
                for regel in regels:
                    self.assertIn(regel, html)

    def test_nl_houdt_geen_vreemde_labels(self) -> None:
        html = self.html("nl")
        for vreemd in (">Collection<", ">Abholung<", ">Retrait<", "Continue shopping"):
            self.assertNotIn(vreemd, html)

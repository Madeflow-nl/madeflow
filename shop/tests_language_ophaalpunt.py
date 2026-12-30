"""Zelf afhalen bij het ophaalpunt (QR-taplijst) in vier talen (tekstbatch 49T035)."""

from __future__ import annotations

import re

from django.conf import settings
from django.core.cache import cache
from django.test import Client

from core.test_base import TwoTenantTestCase

VERWACHT = {
    "nl": (
        "<title>Tik aan wat je meeneemt | ",
        '<h1 class="osp-title">Tik aan wat je meeneemt</h1>',
        "&middot; Ophaalpunt</p>",
        ">Even laden...</div>",
        ">Dit ophaalpunt heeft nog geen producten.</div>",
        "'Voeg %(naam)s toe'.replace('%(naam)s'",
        "' per stuk'",
        "'Nog niets gekozen'",
        ">E-mailadres voor een bonnetje (optioneel)</label>",
        '<div class="osp-paybar-label">Totaal</div>',
        '<span x-show="!submitting">Afrekenen</span>',
    ),
    "en": (
        "<title>Tap what you’re taking | ",
        "&middot; Self-service point</p>",
        ">Loading...</div>",
        "'Add %(naam)s'.replace('%(naam)s'",
        "'Remove one %(naam)s'.replace(",
        "' each'",
        ">Email address for a receipt (optional)</label>",
        '<div class="osp-paybar-label">Total</div>',
        '<span x-show="!submitting">Checkout</span>',
    ),
    "de": (
        ">Tippe an, was du mitnimmst</h1>",
        "'Eins mehr: %(naam)s'.replace(",
        "'Noch nichts ausgewählt'",
    ),
    "fr": (
        ">Touchez ce que vous emportez</h1>",
        ">Impossible de charger les produits. Veuillez réessayer.</div>",
        "'Un de moins : %(naam)s'.replace(",
    ),
}


class OphaalpuntTalenTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.selfservice_pickup_enabled = True
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["selfservice_pickup_enabled", "language_pack"])
        cache.clear()

    def _html(self, taal: str) -> str:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
        response = client.get("/ophaalpunt/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        html = " ".join(response.content.decode().split())
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))

    def test_taplijst_in_vier_talen_nl_woordelijk(self) -> None:
        for taal, regels in VERWACHT.items():
            html = self._html(taal)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)

    def test_productnaam_alleen_via_alpine(self) -> None:
        """De naam komt pas in de browser in het label; de server zet geen naam in de zin."""
        html = self._html("en")
        self.assertNotIn("'Add ' + p.name", html)
        self.assertIn("function () { return p.name; }", html)

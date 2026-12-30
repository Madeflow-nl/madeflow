"""Kaartprijs en "Gratis" in de mandregels in vier talen (tekstbatch 46T020)."""

from __future__ import annotations

import gettext
import re
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.test import override_settings

from core.test_base import TwoTenantTestCase

LOCALE = Path(settings.BASE_DIR) / "locale"
BRON = Path(settings.BASE_DIR) / "static/js/webshop/products-page.js"
VERWACHT = {
    "nl": ("Gratis", "Prijs op aanvraag", "Vanaf %(prijs)s", "Verwijderen"),
    "en": ("Free", "Price on request", "From %(prijs)s", "Remove"),
    "de": ("Kostenlos", "Preis auf Anfrage", "Ab %(prijs)s", "Entfernen"),
    "fr": ("Gratuit", "Prix sur demande", "À partir de %(prijs)s", "Retirer"),
}


@override_settings(ALLOWED_HOSTS=["*"])
class KaartprijsTalenTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.webshop_dag_vooraf = False
        self.tenant.save()
        cache.clear()

    def test_js_catalogus_in_vier_talen(self) -> None:
        for taal, (gratis, aanvraag, vanaf, _) in VERWACHT.items():
            catalogus = gettext.translation("djangojs", localedir=LOCALE, languages=[taal])
            with self.subTest(taal=taal):
                self.assertEqual(catalogus.pgettext("prijs", "Gratis"), gratis)
                self.assertEqual(catalogus.gettext("Prijs op aanvraag"), aanvraag)
                self.assertEqual(catalogus.gettext("Vanaf %(prijs)s"), vanaf)

    def test_bron_gebruikt_hele_zin_en_context(self) -> None:
        js = BRON.read_text(encoding="utf-8")
        self.assertIn("return pgettext('prijs', 'Gratis');", js)
        self.assertIn(
            "winkelZin(gettext('Vanaf %(prijs)s'), { prijs: this.formatPrice(laagste) })", js
        )
        self.assertNotIn("'Vanaf ' +", js)

    def test_mandregels_cadeau_en_actie(self) -> None:
        for taal, (gratis, _, _, verwijderen) in VERWACHT.items():
            self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
            html = self.client.get("/assortiment/", HTTP_HOST=self.TENANT_DOMAIN).content.decode()
            html = re.sub(r"\s*<", "<", re.sub(r">\s*", ">", html))
            with self.subTest(taal=taal):
                # Zijbalk en lade, elk met cadeau- en actieregel.
                self.assertEqual(html.count(f'<span class="gift-cart-free">{gratis}</span>'), 4)
                self.assertGreaterEqual(
                    html.count(f"$dispatch('gift-removed')\">{verwijderen}<"), 4
                )

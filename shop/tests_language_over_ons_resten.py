""""Over ons", locatietegel en "prijs volgt" in de paginataal (COMMIT_44T008).

Tabtitel van de Over-ons-pagina, label en terugval-alt van de Over-ons-kaarten op de
homepage, de knop "Wijzig" in de locatietegel en "prijs volgt" op de kleine themakaart.
De eigen kop van de bakker (`about_heading`) blijft letterlijk. NL woordelijk gelijk.
"""

from __future__ import annotations

from django.conf import settings
from django.core.cache import cache
from django.template.loader import render_to_string
from django.test import Client, SimpleTestCase, override_settings
from django.utils import translation

from core.test_base import TwoTenantTestCase

VERWACHT = {
    "nl": ("Over ons", "Wijzig", "prijs volgt"),
    "en": ("About us", "Change", "price to follow"),
    "de": ("Über uns", "Ändern", "Preis folgt"),
    "fr": ("À propos", "Modifier", "prix à venir"),
}
KAARTEN = {"about_photo": "/x.jpg", "about_text": "Ons verhaal", "about_text_nl": True}


@override_settings(ROOT_URLCONF="shop.urls")
class OverOnsRestenTalenTests(SimpleTestCase):
    def test_partials_in_de_paginataal(self) -> None:
        for taal, (over, wijzig, volgt) in VERWACHT.items():
            with self.subTest(taal=taal), translation.override(taal):
                kaarten = render_to_string("webshop/includes/_about_cards.html", KAARTEN)
                self.assertIn(f'alt="{over}"', kaarten)
                self.assertIn(f'<div class="angled__label">{over}</div>', kaarten)
                tegel = render_to_string("webshop/includes/_location_tile.html", {})
                self.assertIn(f'@click.stop="resetLocation()">{wijzig}</button>', tegel)
                kaart = render_to_string(
                    "webshop/thema/secties/_prodkaart.html", {"product": {"id": 1, "name": "Desem"}}
                )
                self.assertIn(f'--volgt">{volgt}</span>', kaart)

    def test_eigen_kop_blijft_letterlijk(self) -> None:
        with translation.override("en"):
            html = render_to_string(
                "webshop/includes/_about_cards.html", {**KAARTEN, "about_heading": "Ons erf"}
            )
        self.assertIn('alt="Ons erf"', html)
        self.assertIn('<div class="angled__label">About us</div>', html)


class OverOnsTabtitelTests(TwoTenantTestCase):
    def test_tabtitel_in_de_paginataal(self) -> None:
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        cache.clear()
        for taal, (over, _wijzig, _volgt) in VERWACHT.items():
            client = Client(HTTP_HOST=self.TENANT_DOMAIN)
            client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
            html = " ".join(client.get("/over-ons/").content.decode().split())
            with self.subTest(taal=taal):
                self.assertIn(f"<title> {over} | ", html)

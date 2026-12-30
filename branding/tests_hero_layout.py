"""Tests voor de hero-stand: waar de titel op de homepage staat.

Tekst op de foto is het uitgangspunt. Bij een lichte foto vallen witte letters
weg, en dan zet de bakker de titel eronder. Welke foto licht is weet alleen zij,
dus dit hoort een keuze te zijn en geen aanname van ons.
"""

from __future__ import annotations

from django.test import override_settings

from branding.forms import UitstralingForm
from branding.models import BrandKit
from core.test_base import MadeFlowTestCase


class HeroLayoutVeldTest(MadeFlowTestCase):
    """Het veld heeft een veilige standaard en accepteert alleen bekende standen."""

    def test_standaard_is_tekst_op_de_foto(self) -> None:
        """Wie niets kiest merkt niets: de bestaande stand blijft."""
        self.assertEqual(BrandKit.load(self.tenant).hero_layout, BrandKit.HERO_LAYOUT_OP_FOTO)

    def test_form_accepteert_de_stand_eronder(self) -> None:
        form = UitstralingForm({"hero_layout": BrandKit.HERO_LAYOUT_ONDER_FOTO}, tenant=self.tenant)

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["hero_layout"], BrandKit.HERO_LAYOUT_ONDER_FOTO)

    def test_form_weigert_een_verzonnen_stand(self) -> None:
        form = UitstralingForm({"hero_layout": "schuin_erdoorheen"}, tenant=self.tenant)

        self.assertFalse(form.is_valid())
        self.assertIn("hero_layout", form.errors)

    def test_leeg_valt_terug_op_de_standaard(self) -> None:
        """Fail-closed: geen waarde betekent de bekende stand, niet een lege class."""
        form = UitstralingForm({"hero_layout": ""}, tenant=self.tenant)

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["hero_layout"], BrandKit.HERO_LAYOUT_OP_FOTO)


@override_settings(ROOT_URLCONF="shop.urls")
class HeroLayoutOpDePaginaTest(MadeFlowTestCase):
    """De keuze komt terug als een class op de hero, niet als een tweede template."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.website_theme_enabled = True
        self.tenant.hosting_mode = self.tenant.HOSTING_FULL
        self.tenant.save()
        self.brandkit = BrandKit.load(self.tenant)

    def _html(self) -> str:
        return self.client.get("/", follow=True).content.decode()

    def test_standaard_staat_de_tekst_op_de_foto(self) -> None:
        html = self._html()

        self.assertIn('class="hero hero--home"', html)
        self.assertNotIn("hero--onder", html)

    def test_gekozen_stand_zet_de_tekst_eronder(self) -> None:
        self.brandkit.hero_layout = BrandKit.HERO_LAYOUT_ONDER_FOTO
        self.brandkit.save()

        html = self._html()

        self.assertIn("hero--onder", html)

    def test_beide_standen_gebruiken_hetzelfde_template(self) -> None:
        """Eén hero, één class erbij: anders valt er straks twee keer te onderhouden."""
        for stand in (BrandKit.HERO_LAYOUT_OP_FOTO, BrandKit.HERO_LAYOUT_ONDER_FOTO):
            with self.subTest(stand=stand):
                self.brandkit.hero_layout = stand
                self.brandkit.save()

                response = self.client.get("/", follow=True)

                self.assertTemplateUsed(response, "webshop/thema/homepage.html")

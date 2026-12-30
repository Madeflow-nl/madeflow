"""Service-laag-tests voor branding (read-side helpers).

Hoort op deze plek vanwege de ``service-test-coverage``-gate, die nieuwe
service-functies een test laat hebben in ``<app>/tests_services*.py`` of
``<app>/tests/test_services*.py``.
"""

from __future__ import annotations

from django.core.cache import cache
from django.test import SimpleTestCase

from core.test_base import MadeFlowTestCase

from .models import BrandKit
from .services import effective_thanks_media
from .services.colors import contrast_ratio
from .services.palette import pick_readable_text


class EffectiveThanksMediaTest(MadeFlowTestCase):
    """De media-fallback-keten effective_thanks_media: thanks_video -> welkom-foto -> logo.

    Een gif schuift naar de image-tak (speelt niet af in <video>); poster = image of logo.
    """

    def setUp(self) -> None:
        super().setUp()
        self.brandkit = BrandKit.load(self.tenant)

    def tearDown(self) -> None:
        cache.clear()  # singleton-cache schoonhouden tussen tests

    def _set_media(
        self, *, logo: str = "", welcome_image: str = "", thanks_video: str = ""
    ) -> None:
        """Zet de FileField-namen rauw via .update() (geen save() -> geen image-processing);
        cache.clear() zodat effective_thanks_media's BrandKit.load vers uit de DB leest."""
        BrandKit.objects.filter(pk=self.brandkit.pk).update(
            logo=logo, welcome_image=welcome_image, thanks_video=thanks_video
        )
        cache.clear()

    def test_alleen_logo_poster_valt_terug_op_logo(self) -> None:
        self._set_media(logo="branding/logos/logo.png")
        media = effective_thanks_media(self.tenant)
        self.assertEqual(media.video_url, "")
        self.assertEqual(media.image_url, "")
        self.assertTrue(media.logo_url.endswith("branding/logos/logo.png"))
        self.assertEqual(media.poster_url, media.logo_url)

    def test_welkomfoto_wint_van_logo_als_poster(self) -> None:
        self._set_media(
            logo="branding/logos/logo.png",
            welcome_image="branding/welcome/welkom.jpg",
        )
        media = effective_thanks_media(self.tenant)
        self.assertTrue(media.image_url.endswith("branding/welcome/welkom.jpg"))
        self.assertEqual(media.poster_url, media.image_url)
        self.assertEqual(media.video_url, "")

    def test_mp4_video_met_welkomfoto_als_poster(self) -> None:
        self._set_media(
            logo="branding/logos/logo.png",
            welcome_image="branding/welcome/welkom.jpg",
            thanks_video="branding/thanks/clip.mp4",
        )
        media = effective_thanks_media(self.tenant)
        self.assertTrue(media.video_url.endswith("branding/thanks/clip.mp4"))
        self.assertTrue(media.poster_url.endswith("branding/welcome/welkom.jpg"))

    def test_gif_schuift_naar_image_video_blijft_leeg(self) -> None:
        self._set_media(
            logo="branding/logos/logo.png",
            thanks_video="branding/thanks/anim.gif",
        )
        media = effective_thanks_media(self.tenant)
        self.assertEqual(media.video_url, "")
        self.assertTrue(media.image_url.endswith("branding/thanks/anim.gif"))
        self.assertEqual(media.poster_url, media.image_url)

    def test_geen_tenant_faalt_closed(self) -> None:
        with self.assertRaises(ValueError):
            effective_thanks_media(None)  # type: ignore[arg-type]


class PickReadableTextTest(SimpleTestCase):
    """pick_readable_text kiest de best leesbare tekstkleur tegen een achtergrond.

    Binaire keuze: donkere optie wint zodra die >=4.5:1 haalt; anders de optie
    met het hoogste contrast. Pure functie, geen DB nodig.
    """

    def test_lichte_achtergrond_geeft_donkere_tekst(self) -> None:
        # Donker op wit haalt ruim 4.5:1 -> donkere optie wint.
        self.assertEqual(pick_readable_text("#ffffff", "#1a1a1a"), "#1a1a1a")

    def test_donkere_achtergrond_geeft_wit(self) -> None:
        # Donkere optie haalt geen 4.5:1 op donkere bg; wit scoort hoger -> wit.
        self.assertEqual(pick_readable_text("#1a1a1a", "#333333"), "#ffffff")

    def test_mid_toon_kiest_hoogste_contrast(self) -> None:
        # Mid-toon: geen van beide haalt 4.5:1 -> de optie met hoogste contrast.
        bg, dark, light = "#808080", "#5a5a5a", "#ffffff"
        self.assertLess(contrast_ratio(dark, bg), 4.5)
        self.assertLess(contrast_ratio(light, bg), 4.5)
        winner = max((dark, light), key=lambda c: contrast_ratio(c, bg))
        self.assertEqual(pick_readable_text(bg, dark, light), winner)

    def test_donkere_optie_blijft_voorkeur_bij_gelijke_leesbaarheid(self) -> None:
        # Zodra de donkere optie >=4.5:1 haalt, blijft die de voorkeur.
        self.assertGreaterEqual(contrast_ratio("#595959", "#ffffff"), 4.5)
        self.assertEqual(pick_readable_text("#ffffff", "#595959"), "#595959")

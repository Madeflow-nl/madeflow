"""Tests voor branding/services/theme.py: de tokens van het website-thema.

De twee tonen die K5 niet kent (warm en highlight) worden hier afgeleid. Wat
vastligt: warm blijft leesbaar op de achtergrond van de tenant, highlight is
altijd lichter dan warm, en het palet is nooit half leeg.
"""

from __future__ import annotations

from django.test import TestCase

from branding.services.colors import contrast_ratio
from branding.services.palette import _hex_to_hsl
from branding.services.theme import (
    HIGHLIGHT_HUE,
    PAPIER_CANVAS,
    PRIMARY_DEEP_MAX_LIGHTNESS,
    WARM_HUE,
    derive_highlight,
    derive_ink,
    derive_on_dark,
    derive_primary_deep,
    derive_warm,
    get_theme_tokens,
)
from core.test_base import MadeFlowTestCase

# Accenten met uiteenlopende hue en verzadiging: donkergroen,
# donkerblauw, roze, en een bijna grijze toon als randgeval.
ACCENTEN = ["#33462f", "#1f3b4d", "#7a2f45", "#8d8b86", "#c9a961"]


class DeriveWarmTest(TestCase):
    """De warme toon draagt tekst en moet dus leesbaar blijven."""

    def test_warm_haalt_leescontrast_op_de_achtergrond(self) -> None:
        for accent in ACCENTEN:
            with self.subTest(accent=accent):
                warm, _ = derive_warm(accent, "#f6f1e8")
                self.assertGreaterEqual(contrast_ratio(warm, "#f6f1e8"), 4.5)

    def test_warm_haalt_leescontrast_ook_op_een_wit_vlak(self) -> None:
        for accent in ACCENTEN:
            with self.subTest(accent=accent):
                warm, _ = derive_warm(accent, "#ffffff")
                self.assertGreaterEqual(contrast_ratio(warm, "#ffffff"), 4.5)

    def test_warm_deep_is_donkerder_dan_warm(self) -> None:
        for accent in ACCENTEN:
            with self.subTest(accent=accent):
                warm, warm_deep = derive_warm(accent, "#f6f1e8")
                _, _, licht = _hex_to_hsl(warm)
                _, _, licht_deep = _hex_to_hsl(warm_deep)
                self.assertLess(licht_deep, licht)

    def test_warme_toon_blijft_warm_bij_een_koel_accent(self) -> None:
        """Een groen accent hoort geen groene warme toon te krijgen."""
        warm, _ = derive_warm("#33462f", "#f6f1e8")
        hue, _, _ = _hex_to_hsl(warm)
        self.assertAlmostEqual(hue, WARM_HUE, delta=2.0)

    def test_feller_accent_geeft_sprekender_warm(self) -> None:
        bleek, _ = derive_warm("#8d8b86", "#f6f1e8")
        fel, _ = derive_warm("#c0392b", "#f6f1e8")
        _, verzadiging_bleek, _ = _hex_to_hsl(bleek)
        _, verzadiging_fel, _ = _hex_to_hsl(fel)
        self.assertLess(verzadiging_bleek, verzadiging_fel)


class DeriveHighlightTest(TestCase):
    """De goudtoon staat op donkere vlakken en moet van warm te onderscheiden zijn."""

    def test_highlight_ligt_op_de_goud_hue(self) -> None:
        for accent in ACCENTEN:
            with self.subTest(accent=accent):
                hue, _, _ = _hex_to_hsl(derive_highlight(accent))
                self.assertAlmostEqual(hue, HIGHLIGHT_HUE, delta=2.0)

    def test_highlight_is_lichter_dan_warm(self) -> None:
        for accent in ACCENTEN:
            with self.subTest(accent=accent):
                warm, _ = derive_warm(accent, "#f6f1e8")
                _, _, licht_warm = _hex_to_hsl(warm)
                _, _, licht_highlight = _hex_to_hsl(derive_highlight(accent))
                self.assertGreater(licht_highlight, licht_warm)

    def test_highlight_leesbaar_op_een_donker_vlak(self) -> None:
        for accent in ACCENTEN:
            with self.subTest(accent=accent):
                self.assertGreaterEqual(contrast_ratio(derive_highlight(accent), "#24331f"), 3.0)


class GetThemeTokensTest(MadeFlowTestCase):
    """Het palet is altijd compleet en volgt de instellingen van de tenant."""

    VERWACHTE_SLEUTELS = {
        "canvas",
        "surface",
        "muted",
        "ink",
        "ink-soft",
        "line",
        "primary",
        "primary-deep",
        "on-primary",
        "warm",
        "warm-deep",
        "highlight",
        "on-dark",
        "on-dark-soft",
        "on-dark-faint",
        "danger",
        "shadow",
        "shadow-soft",
        "header-bg",
        "veil-strong",
        "veil-mid",
        "veil-soft",
        "focus-ring",
        "on-primary-soft",
        "on-primary-faint",
        "font-display",
        "font-text",
        "font-ui",
    }

    def test_palet_is_compleet_en_niets_is_leeg(self) -> None:
        tokens = get_theme_tokens(self.tenant)

        self.assertEqual(set(tokens), self.VERWACHTE_SLEUTELS)
        for sleutel, waarde in tokens.items():
            with self.subTest(sleutel=sleutel):
                self.assertTrue(waarde.strip(), f"{sleutel} is leeg")

    def test_kleuren_zijn_geldige_hex_waarden(self) -> None:
        tokens = get_theme_tokens(self.tenant)

        for sleutel in (
            "canvas",
            "surface",
            "muted",
            "ink",
            "line",
            "primary",
            "warm",
            "highlight",
        ):
            with self.subTest(sleutel=sleutel):
                self.assertRegex(tokens[sleutel], r"^#[0-9a-fA-F]{6}$")

    def test_zonder_tenant_valt_het_palet_niet_om(self) -> None:
        tokens = get_theme_tokens(None)

        self.assertEqual(set(tokens), self.VERWACHTE_SLEUTELS)
        self.assertTrue(all(waarde.strip() for waarde in tokens.values()))


class ThemeTokenOverrideTest(MadeFlowTestCase):
    """Een ingevuld veld wint van de afleiding, leeg laat de afleiding staan."""

    def setUp(self) -> None:
        super().setUp()
        from branding.models import BrandKit

        self.brandkit = BrandKit.load(self.tenant)

    def test_ingevulde_warme_kleur_wint(self) -> None:
        self.brandkit.theme_color_warm = "#b5522f"
        self.brandkit.save()

        tokens = get_theme_tokens(self.tenant)

        self.assertEqual(tokens["warm"], "#b5522f")

    def test_ingevulde_warme_kleur_bepaalt_ook_de_donkere_variant(self) -> None:
        self.brandkit.theme_color_warm = "#b5522f"
        self.brandkit.save()

        tokens = get_theme_tokens(self.tenant)

        _, _, licht = _hex_to_hsl(tokens["warm"])
        _, _, licht_deep = _hex_to_hsl(tokens["warm-deep"])
        self.assertLess(licht_deep, licht)

    def test_ingevulde_goudtoon_wint(self) -> None:
        self.brandkit.theme_color_highlight = "#d9a441"
        self.brandkit.save()

        tokens = get_theme_tokens(self.tenant)

        self.assertEqual(tokens["highlight"], "#d9a441")

    def test_leeg_veld_laat_de_afleiding_staan(self) -> None:
        self.brandkit.theme_color_warm = ""
        self.brandkit.theme_color_highlight = ""
        self.brandkit.save()

        tokens = get_theme_tokens(self.tenant)

        self.assertEqual(tokens["warm"], derive_warm(tokens["primary"], tokens["canvas"])[0])
        self.assertEqual(tokens["highlight"], derive_highlight(tokens["primary"]))


class ThemaCssViewTest(MadeFlowTestCase):
    """De view zet elk token om in een CSS-variabele met het --thema-voorvoegsel."""

    def _css(self) -> str:
        from django.test import RequestFactory

        from branding.views import thema_css

        request = RequestFactory().get("/branding/thema.css")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        return thema_css(request).content.decode()

    def test_elk_token_staat_in_de_css(self) -> None:
        css = self._css()

        for naam, waarde in get_theme_tokens(self.tenant).items():
            with self.subTest(token=naam):
                self.assertIn(f"--thema-{naam}: {waarde};", css)

    def test_css_wordt_als_stylesheet_geserveerd(self) -> None:
        from django.test import RequestFactory

        from branding.views import thema_css

        request = RequestFactory().get("/branding/thema.css")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        response = thema_css(request)

        self.assertEqual(response["Content-Type"], "text/css")
        self.assertIn("max-age", response["Cache-Control"])

    def test_de_route_is_bereikbaar(self) -> None:
        from django.urls import reverse

        response = self.client.get(reverse("branding:thema_css"))

        self.assertEqual(response.status_code, 200)
        self.assertIn("--thema-primary:", response.content.decode())

    def test_geen_lege_variabele_in_de_css(self) -> None:
        """Een lege waarde laat het thema kleurloos vallen, dus die mag er niet zijn."""
        for regel in self._css().splitlines():
            if "--thema-" in regel:
                with self.subTest(regel=regel):
                    waarde = regel.split(":", 1)[1].strip().rstrip(";")
                    self.assertTrue(waarde)


class DeriveOnDarkTest(TestCase):
    """Tekst op een donker vlak moet leesbaar zijn, ook bij een licht accent."""

    DONKERE_VLAKKEN = ["#24331f", "#132836", "#57202f", "#2b2a26"]

    def test_hoofdtekst_haalt_leescontrast(self) -> None:
        for vlak in self.DONKERE_VLAKKEN:
            with self.subTest(vlak=vlak):
                op_donker, _ = derive_on_dark("#f6f1e8", vlak)
                self.assertGreaterEqual(contrast_ratio(op_donker, vlak), 4.5)

    def test_bijtekst_haalt_het_lagere_contrast(self) -> None:
        for vlak in self.DONKERE_VLAKKEN:
            with self.subTest(vlak=vlak):
                _, gedempt = derive_on_dark("#f6f1e8", vlak)
                self.assertGreaterEqual(contrast_ratio(gedempt, vlak), 3.0)

    def test_ook_leesbaar_als_het_vlak_juist_licht_is(self) -> None:
        """Een bakkerij met een lichte knopkleur mag geen onleesbare footer krijgen."""
        for vlak in ("#f2e5a0", "#ffffff", "#e8c8d8"):
            with self.subTest(vlak=vlak):
                op_donker, _ = derive_on_dark("#f6f1e8", vlak)
                self.assertGreaterEqual(contrast_ratio(op_donker, vlak), 4.5)

    def test_houdt_de_tint_van_de_paginakleur(self) -> None:
        warm_hue, _, _ = _hex_to_hsl("#f6f1e8")
        op_donker, _ = derive_on_dark("#f6f1e8", "#24331f")
        hue, _, _ = _hex_to_hsl(op_donker)

        self.assertAlmostEqual(hue, warm_hue, delta=6.0)


class DoorschijnendeTintenTest(MadeFlowTestCase):
    """De rgba-tokens zijn in Python berekend, want Safari 14 kent color-mix niet."""

    def test_tinten_zijn_geldige_rgba_waarden(self) -> None:
        tokens = get_theme_tokens(self.tenant)

        for sleutel in (
            "shadow",
            "shadow-soft",
            "header-bg",
            "veil-strong",
            "veil-mid",
            "veil-soft",
            "focus-ring",
            "on-primary-soft",
            "on-primary-faint",
        ):
            with self.subTest(sleutel=sleutel):
                self.assertRegex(tokens[sleutel], r"^rgba\(\d+, ?\d+, ?\d+, ?[\d.]+\)$")

    def test_de_waas_loopt_van_dicht_naar_doorzichtig(self) -> None:
        tokens = get_theme_tokens(self.tenant)

        def alpha(waarde: str) -> float:
            return float(waarde.rstrip(")").split(",")[-1])

        self.assertGreater(alpha(tokens["veil-strong"]), alpha(tokens["veil-mid"]))
        self.assertGreater(alpha(tokens["veil-mid"]), alpha(tokens["veil-soft"]))


class PapierkleurTest(MadeFlowTestCase):
    """Het thema begint op warm papier, tenzij de bakkerij zelf iets kiest."""

    def setUp(self) -> None:
        super().setUp()
        from branding.models import BrandKit

        self.brandkit = BrandKit.load(self.tenant)

    def test_zonder_eigen_achtergrond_is_het_papier_warm(self) -> None:
        """Anders leidt K5 de achtergrond af uit het accent en wordt hij koel."""
        self.brandkit.color_background = ""
        self.brandkit.save()

        self.assertEqual(get_theme_tokens(self.tenant)["canvas"], PAPIER_CANVAS)

    def test_een_koel_accent_maakt_het_papier_niet_koel(self) -> None:
        self.brandkit.color_accent = "#1f3b4d"
        self.brandkit.color_background = ""
        self.brandkit.save()

        self.assertEqual(get_theme_tokens(self.tenant)["canvas"], PAPIER_CANVAS)

    def test_een_eigen_achtergrond_wint(self) -> None:
        self.brandkit.color_background = "#eef4ff"
        self.brandkit.save()

        self.assertEqual(get_theme_tokens(self.tenant)["canvas"], "#eef4ff")

    def test_de_tekst_blijft_leesbaar_op_het_warme_papier(self) -> None:
        self.brandkit.color_background = ""
        self.brandkit.save()

        tokens = get_theme_tokens(self.tenant)

        self.assertGreaterEqual(contrast_ratio(tokens["ink"], tokens["canvas"]), 4.5)
        self.assertGreaterEqual(contrast_ratio(tokens["warm"], tokens["canvas"]), 4.5)


class DerivePrimaryDeepTest(TestCase):
    """De diepe merkkleur draagt de koppen en het footer-vlak."""

    def test_altijd_donkerder_dan_het_accent(self) -> None:
        for accent in ACCENTEN:
            with self.subTest(accent=accent):
                _, _, licht_accent = _hex_to_hsl(accent)
                _, _, licht_deep = _hex_to_hsl(derive_primary_deep(accent))
                self.assertLess(licht_deep, licht_accent)

    def test_ook_diep_bij_een_licht_accent(self) -> None:
        """Een bakkerij met een licht logo krijgt geen lichtgele footer."""
        for accent in ("#f2e5a0", "#ffd9e8", "#e8f4ff"):
            with self.subTest(accent=accent):
                _, _, licht = _hex_to_hsl(derive_primary_deep(accent))
                self.assertLessEqual(licht, PRIMARY_DEEP_MAX_LIGHTNESS + 0.5)

    def test_houdt_de_tint_van_het_merk(self) -> None:
        hue_accent, _, _ = _hex_to_hsl("#33462f")
        hue_deep, _, _ = _hex_to_hsl(derive_primary_deep("#33462f"))

        self.assertAlmostEqual(hue_deep, hue_accent, delta=2.0)

    def test_lichte_tekst_is_leesbaar_op_het_diepe_vlak(self) -> None:
        for accent in ACCENTEN:
            with self.subTest(accent=accent):
                diep = derive_primary_deep(accent)
                op_donker, _ = derive_on_dark("#f6f1e8", diep)
                self.assertGreaterEqual(contrast_ratio(op_donker, diep), 4.5)


class PrimaryDeepInHetPaletTest(MadeFlowTestCase):
    """In het volledige palet is de diepe kleur ook echt de diepste."""

    def test_primary_deep_is_donkerder_dan_primary(self) -> None:
        tokens = get_theme_tokens(self.tenant)

        _, _, licht_primary = _hex_to_hsl(tokens["primary"])
        _, _, licht_deep = _hex_to_hsl(tokens["primary-deep"])
        self.assertLess(licht_deep, licht_primary)


class DeriveInkTest(TestCase):
    """De tekstkleur volgt het papier, niet het accent."""

    def test_leescontrast_op_het_papier(self) -> None:
        for papier in (PAPIER_CANVAS, "#ffffff", "#f4f4f2", "#fdf3f1"):
            with self.subTest(papier=papier):
                ink, _ = derive_ink(papier)
                self.assertGreaterEqual(contrast_ratio(ink, papier), 4.5)

    def test_gedempte_tekst_haalt_ook_leescontrast(self) -> None:
        for papier in (PAPIER_CANVAS, "#ffffff"):
            with self.subTest(papier=papier):
                _, gedempt = derive_ink(papier)
                self.assertGreaterEqual(contrast_ratio(gedempt, papier), 4.5)

    def test_gedempt_is_lichter_dan_gewoon(self) -> None:
        ink, gedempt = derive_ink(PAPIER_CANVAS)

        _, _, licht = _hex_to_hsl(ink)
        _, _, licht_gedempt = _hex_to_hsl(gedempt)
        self.assertGreater(licht_gedempt, licht)

    def test_blijft_in_de_warme_hoek_van_de_kleurcirkel(self) -> None:
        """Op warm papier hoort warme tekst, geen groenzweem uit het logo.

        Niet op de exacte tint toetsen: bij zes procent verzadiging schuift de
        hue tot tien graden door de afronding naar 8-bits kleur. Wat telt is dat
        hij warm blijft.
        """
        ink, _ = derive_ink(PAPIER_CANVAS)
        hue, _, _ = _hex_to_hsl(ink)

        self.assertTrue(20.0 <= hue <= 60.0, f"tint {hue:.0f} ligt buiten de warme hoek")

    def test_levert_dezelfde_tekstkleur_als_de_bron(self) -> None:
        """Het ontwerp waar dit vandaan komt gebruikt #2b2a26 op dit papier."""
        ink, _ = derive_ink(PAPIER_CANVAS)

        self.assertEqual(ink, "#2b2a26")

    def test_een_groen_accent_maakt_de_tekst_niet_groen(self) -> None:
        ink, _ = derive_ink(PAPIER_CANVAS)
        hue, _, _ = _hex_to_hsl(ink)

        self.assertNotAlmostEqual(hue, 109.0, delta=20.0)

"""Handheld-opmaak van het verkoopscherm en het mandje (PLAN_KASSA_HANDHELD COMMIT_13).

Alleen op een smal scherm, zonder !important en zonder eigen kleuren (de --k-* tokens); de shell laadt
het bestand na handheld.css zodat het op dezelfde specificiteit wint.
"""

from __future__ import annotations

import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

_BASIS = Path(settings.BASE_DIR)
_CSS = _BASIS / "static/css/kassa/handheld_verkoop.css"


class HandheldOpmaakTests(SimpleTestCase):
    def test_shell_laadt_het_na_handheld(self) -> None:
        shell = (_BASIS / "kassa/templates/kassa/shell.html").read_text()
        self.assertLess(
            shell.index("css/kassa/handheld.css"), shell.index("css/kassa/handheld_verkoop.css")
        )

    def test_alleen_op_een_smal_scherm(self) -> None:
        css = re.sub(r"/\*.*?\*/", "", _CSS.read_text(), flags=re.S)
        buiten = css.split("@media (max-width: 640px)")[0].strip()
        self.assertEqual(buiten, "")
        self.assertEqual(css.count("@media"), 1)

    def test_geen_important_en_geen_eigen_kleuren(self) -> None:
        css = re.sub(r"/\*.*?\*/", "", _CSS.read_text(), flags=re.S)
        self.assertNotIn("!important", css)
        self.assertIsNone(re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(", css))

    def test_mandje_over_het_hele_scherm_met_grote_sluitknop(self) -> None:
        css = _CSS.read_text()
        self.assertIn("height: 100dvh", css)
        self.assertRegex(css, r"\.k-sheet-close \{[^}]*width: 48px")

    def test_geen_tafelstrook_en_categorie_als_een_knop(self) -> None:
        """De productowner 12 dec: "1a" tafelstrook weg (Zaal toont het aantal), "2b" categorie als één knop."""
        css = _CSS.read_text()
        self.assertRegex(css, r"\.k-opentafels--paneel \{ display: none; \}")
        self.assertRegex(css, r"\.pos-quick-more \{[^}]*inset: 0")
        self.assertIn(".pos-quick-more.is-active", css)


_BLAD = _BASIS / "static/css/kassa/handheld_blad.css"


def _zonder_commentaar(pad: Path) -> str:
    return re.sub(r"/\*.*?\*/", "", pad.read_text(), flags=re.S)


class HandheldBladTests(SimpleTestCase):
    """COMMIT_14: het keuzeblad zoals de proef van de productowner (10 dec)."""

    def test_shell_laadt_het_na_het_verkoopscherm(self) -> None:
        shell = (_BASIS / "kassa/templates/kassa/shell.html").read_text()
        self.assertLess(
            shell.index("css/kassa/handheld_verkoop.css"),
            shell.index("css/kassa/handheld_blad.css"),
        )

    def test_alleen_op_een_smal_scherm_zonder_important_of_eigen_kleuren(self) -> None:
        css = _zonder_commentaar(_BLAD)
        self.assertEqual(css.split("@media (max-width: 640px)")[0].strip(), "")
        self.assertEqual(css.count("@media"), 1)
        self.assertNotIn("!important", css)
        self.assertIsNone(re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(", css))

    def test_gekozen_keuze_is_goud_uit_de_tokens(self) -> None:
        """De productowner 10 dec: gekozen chip en vol slot zoals de proef (#F7EBCF, rand #C89A3D)."""
        stijl = (_BASIS / "static/css/kassa/kassa_stijl.css").read_text()
        self.assertIn("--k-bon-goud: #F7EBCF;", stijl)
        self.assertIn("--k-bon-goud-rand: #C89A3D;", stijl)
        css = _BLAD.read_text()
        self.assertRegex(css, r"\.k-blad-chip\.is-aan,[^{]*\{[^}]*var\(--k-bon-goud-rand\)")
        self.assertRegex(css, r"\.k-blad-slot\.is-vol \{[^}]*var\(--k-bon-goud\)")

    def test_sluitknop_als_bon_blokje_van_44(self) -> None:
        self.assertRegex(_BLAD.read_text(), r"\.k-blad-sluit \{[^}]*width: 44px;[^}]*height: 44px")


_ZAAL = _BASIS / "static/css/kassa/handheld_zaal.css"


class HandheldZaalTests(SimpleTestCase):
    """COMMIT_14: categorielijst, zaal en tafel in dezelfde uitstraling als het verkoopscherm."""

    def test_shell_laadt_het_na_het_verkoopscherm(self) -> None:
        shell = (_BASIS / "kassa/templates/kassa/shell.html").read_text()
        self.assertLess(
            shell.index("css/kassa/handheld_verkoop.css"),
            shell.index("css/kassa/handheld_zaal.css"),
        )

    def test_alleen_op_een_smal_scherm_zonder_important_of_eigen_kleuren(self) -> None:
        css = _zonder_commentaar(_ZAAL)
        self.assertEqual(css.split("@media (max-width: 640px)")[0].strip(), "")
        self.assertEqual(css.count("@media"), 1)
        self.assertNotIn("!important", css)
        self.assertIsNone(re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(", css))
        # :has() kost bij elke DOM-wijziging stijlwerk; op de handheld telt elke milliseconde.
        self.assertNotIn(":has(", css)

    def test_sluitknoppen_als_bon_blokje_van_44(self) -> None:
        css = _ZAAL.read_text()
        self.assertRegex(css, r"\.pos-cat-dropdown-close \{[^}]*width: 44px;[^}]*height: 44px")
        self.assertRegex(css, r"\.k-tafelpaneel-sluit \{[^}]*width: 44px;[^}]*height: 44px")

    def test_tafel_over_het_hele_scherm_met_vaste_kop(self) -> None:
        """Misbruik: een tafel met veel regels scrollt binnen het paneel, de kop blijft staan."""
        css = _ZAAL.read_text()
        treffer = re.search(r"\.k-zaal-kolom > \.k-tafelpaneel \{([^}]*)\}", css)
        assert treffer is not None
        blok = treffer.group(1)
        for regel in ("position: fixed;", "inset: 0;", "height: 100dvh;", "max-height: none;"):
            with self.subTest(regel=regel):
                self.assertIn(regel, blok)
        paneel = (_BASIS / "static/css/kassa/tafel_paneel.css").read_text()
        self.assertRegex(paneel, r"\.k-tafelpaneel-kop \{[^}]*flex: none;")
        self.assertRegex(paneel, r"\.k-tafelpaneel-regels \{[^}]*flex: 1;")
        self.assertRegex(paneel, r"\.k-tafelpaneel-voet \{[^}]*flex: none;")

    def test_categorielijst_boven_de_voet(self) -> None:
        css = _ZAAL.read_text()
        self.assertRegex(css, r"\.pos-cat-dropdown \{[^}]*position: fixed;[^}]*bottom: 10px;")


_BETALEN = _BASIS / "static/css/kassa/handheld_betalen.css"
_VENSTERS = _BASIS / "static/css/kassa/handheld_vensters.css"
_PIN = _BASIS / "static/css/kassa/handheld_pin.css"


class HandheldAfrekenenEnVenstersTests(SimpleTestCase):
    """COMMIT_15: afrekenen, splitsen, korting, losse verkoop, cadeaubon, pinscherm, profiel en offline."""

    def test_alleen_op_een_smal_scherm_zonder_important_of_eigen_kleuren(self) -> None:
        for pad in (_BETALEN, _VENSTERS, _PIN):
            with self.subTest(pad=pad.name):
                css = _zonder_commentaar(pad)
                self.assertEqual(css.split("@media (max-width: 640px)")[0].strip(), "")
                self.assertEqual(css.count("@media"), 1)
                self.assertNotIn("!important", css)
                self.assertIsNone(re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(", css))
                self.assertNotIn(":has(", css)
                # Geen eigen lagen: de lagenladder (C2) blijft de enige bron van z-index.
                self.assertNotIn("z-index", css)

    def test_shell_laadt_ze_na_het_verkoopscherm(self) -> None:
        shell = (_BASIS / "kassa/templates/kassa/shell.html").read_text()
        for naam in ("handheld_betalen.css", "handheld_vensters.css"):
            with self.subTest(naam=naam):
                self.assertLess(
                    shell.index("css/kassa/handheld_verkoop.css"), shell.index(f"css/kassa/{naam}")
                )

    def test_pinpaginas_laden_de_tokens_alleen_op_de_handheld(self) -> None:
        stijl = (_BASIS / "static/css/kassa/kassa_stijl.css").read_text()
        self.assertIn("body.kassa,\nbody.kpin-page {", stijl)
        for naam in ("pin_unlock.html", "pin_set.html", "profiel.html"):
            with self.subTest(naam=naam):
                html = (_BASIS / "kassa/templates/kassa" / naam).read_text()
                self.assertRegex(
                    html,
                    r'media="\(max-width: 640px\)"\s+href="\{% static \'css/kassa/kassa_stijl\.css\' %\}"',
                )
                self.assertLess(
                    html.index("css/kassa/pin_login.css"), html.index("css/kassa/handheld_pin.css")
                )

    def test_hoofdknoppen_64_en_sluitknop_als_bon_blokje_van_44(self) -> None:
        betalen = _BETALEN.read_text()
        self.assertRegex(betalen, r"\.k-btn-pay--hero \{[^}]*min-height: 64px")
        vensters = _VENSTERS.read_text()
        self.assertRegex(vensters, r"\.pos-free-modal-close \{[^}]*width: 44px;[^}]*height: 44px")
        self.assertRegex(vensters, r"\.pos-free-add,[^{]*\{[^}]*min-height: 64px")
        self.assertRegex(_PIN.read_text(), r"\.k-pin-button \{[^}]*min-height: 64px")

    def test_geen_groen_op_randen_of_tekst_van_de_gewone_knoppen(self) -> None:
        """Afspraak (2): kleur van de zaak alleen voor actie; Contant, QR en Splitsen zijn papier en inkt."""
        treffer = re.search(r"\.pos-summary \.k-btn-pay \{([^}]*)\}", _BETALEN.read_text())
        assert treffer is not None
        self.assertIn("var(--k-bon-regel)", treffer.group(1))
        self.assertIn("var(--k-bon-inkt)", treffer.group(1))
        self.assertNotIn("--k-knop", treffer.group(1))

    def test_offline_melding_dekt_afrekenen_niet_af(self) -> None:
        """Misbruik: offline moet afrekenen met contant kunnen; de melding stond vast over de voet."""
        self.assertRegex(_VENSTERS.read_text(), r"\.offline-balk \{[^}]*position: static;")

    def test_sluitknop_tijdens_pinbetaling_breekt_de_betaling_niet_af(self) -> None:
        """Misbruik: het sluit-blokje van het mandje sluit alleen het blad; afbreken gaat via Annuleren
        (cancelPinSale), dat de terminal eerst vrijgeeft. De opmaak verbergt Annuleren niet."""
        verkoop = (_BASIS / "templates/kassa/verkoop.html").read_text()
        sluit = re.search(r'class="k-sheet-close"\s*@click="([^"]*)"', verkoop)
        assert sluit is not None
        self.assertEqual(sluit.group(1), "cartOpen = false")
        self.assertRegex(verkoop, r'pos-btn--cancel"[^>]*@click="cancelPinSale\(\)"')
        for pad in (_BETALEN, _VENSTERS):
            with self.subTest(pad=pad.name):
                css = _zonder_commentaar(pad)
                self.assertIsNone(re.search(r"pos-btn--cancel[^{]*\{[^}]*display: none", css))


class VasteBovenbalkTests(SimpleTestCase):
    """De productowner 15 dec: kassa- en categorieknop blijven staan als je scrolt."""

    def test_kop_en_categorierij_blijven_staan(self) -> None:
        css = _zonder_commentaar(_CSS)
        self.assertRegex(css, r"\.k-topbar \{\s*position: sticky;\s*top: 0;")
        self.assertRegex(css, r"\.k-verkoop \.pos-tabbar-row \{\s*position: sticky;")

    def test_geen_scrollvak_eromheen(self) -> None:
        """overflow: hidden op body, layout of picker maakt een scrollvak en dan plakt sticky niet."""
        css = _zonder_commentaar(_CSS)
        self.assertIn("body.kassa { overflow-x: clip; }", css)
        self.assertIn(".k-verkoop .pos-product-picker { overflow: clip; }", css)

    def test_binnen_het_mediablok_en_niet_genest(self) -> None:
        """Na het mediablok staan losse regels (.hh-menu); daarbinnen genest telt de regel niet."""
        css = _zonder_commentaar(_CSS)
        self.assertLess(css.index("body.kassa { overflow-x: clip; }"), css.index(".hh-menu-dek {"))

    def test_lagen_via_token(self) -> None:
        css = _zonder_commentaar(_CSS)
        self.assertNotRegex(css, r"z-index: (?:[6-9]\d|\d{3,})")
        self.assertIn("var(--k-z-kop, 40)", css)

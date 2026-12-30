"""Bewaakt dat het website-thema kleurloos blijft zonder tenant.

Het thema staat of valt met één regel: geen enkele vaste kleur in
``static/css/webshop/thema.css``. Zet iemand er een neer, dan krijgt de
volgende bakkerij stilletjes de kleuren van de eerste bakkerij, en dat valt pas op
als er een tweede tenant op staat.

Maatvoering (breedte, ronding, overgangen) mag wel vast: dat is de vorm van
het ontwerp, niet de huisstijl.
"""

from __future__ import annotations

import re
from pathlib import Path

from django.test import TestCase

THEMA_CSS = Path(__file__).resolve().parent.parent / "static" / "css" / "webshop" / "thema.css"

# Hex-kleuren en rgb/rgba met getallen. `rgba(var(--x), .5)` telt niet mee:
# dat is een token met een eigen doorzichtigheid, geen vaste kleur.
KLEUR_PATROON = re.compile(r"#[0-9a-fA-F]{3,8}\b|rgba?\(\s*\d")

# Kleurnamen die een waarde zijn, niet een sleutelwoord als `transparent`,
# `currentColor` of `inherit`.
BENOEMDE_KLEUREN = re.compile(
    r"(?<![\w-])(white|black|red|green|blue|orange|gold|beige|brown|pink|"
    r"grey|gray|silver|ivory|cream|tan|olive|navy|teal|maroon)(?![\w-])",
    re.IGNORECASE,
)


class ThemaCssHeeftGeenVasteKleurenTest(TestCase):
    """Alle kleur komt uit /branding/thema.css, niets uit de stylesheet zelf."""

    def setUp(self) -> None:
        self.inhoud = THEMA_CSS.read_text()

    def test_bestand_bestaat_en_is_niet_leeg(self) -> None:
        self.assertTrue(THEMA_CSS.exists(), f"{THEMA_CSS} ontbreekt")
        self.assertGreater(len(self.inhoud.splitlines()), 100)

    def test_geen_hex_of_rgb_kleuren(self) -> None:
        overtredingen = [
            f"regel {nummer}: {regel.strip()}"
            for nummer, regel in enumerate(self.inhoud.splitlines(), start=1)
            if KLEUR_PATROON.search(regel)
        ]

        self.assertEqual(
            overtredingen,
            [],
            "Vaste kleur in thema.css. Gebruik een --thema-token, anders erft de "
            "volgende bakkerij de kleuren van de eerste bakkerij:\n" + "\n".join(overtredingen),
        )

    def test_geen_benoemde_kleuren(self) -> None:
        overtredingen = [
            f"regel {nummer}: {regel.strip()}"
            for nummer, regel in enumerate(self.inhoud.splitlines(), start=1)
            if BENOEMDE_KLEUREN.search(regel)
        ]

        self.assertEqual(
            overtredingen, [], "Benoemde kleur in thema.css:\n" + "\n".join(overtredingen)
        )

    def test_elk_gebruikt_token_wordt_ook_geserveerd(self) -> None:
        """Een token dat de service niet levert, valt in de browser op niets terug."""
        from branding.services.theme import get_theme_tokens

        gebruikt = set(re.findall(r"var\(\s*(--thema-[a-z-]+)", self.inhoud))
        geleverd = {f"--thema-{naam}" for naam in get_theme_tokens(None)}

        self.assertEqual(
            gebruikt - geleverd,
            set(),
            "thema.css gebruikt tokens die branding/services/theme.py niet levert",
        )


class OpDonkerGebruiktHetJuisteTokenTest(TestCase):
    """``on-primary`` hoort alleen op een vlak in de accentkleur.

    Het is de tekstkleur die tegen het accent is uitgerekend, en die is bij een
    lichte accentkleur juist donker. Stond hij op een donker vlak (hero, footer,
    donkere sectie), dan werd de tekst daar zwart op zwart. Voor donkere vlakken
    is ``on-dark`` het token. Deze test legt dat vast, want de fout is bij een
    donker accent niet te zien: dan zijn beide tokens bijna wit.
    """

    def setUp(self) -> None:
        self.blokken = re.findall(r"([^{}]+)\{([^{}]*)\}", THEMA_CSS.read_text())

    def test_on_primary_alleen_op_een_vlak_in_de_accentkleur(self) -> None:
        overtredingen = [
            selector.strip().splitlines()[-1].strip()
            for selector, blok in self.blokken
            if "--thema-on-primary" in blok and "background: var(--thema-primary)" not in blok
        ]

        self.assertEqual(
            overtredingen,
            [],
            "on-primary staat op een vlak dat niet de accentkleur heeft. Gebruik "
            "on-dark (of on-dark-soft/-faint) op donkere vlakken:\n" + "\n".join(overtredingen),
        )

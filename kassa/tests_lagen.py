"""Lagenladder van de kassa (PLAN_KASSA_HANDHELD COMMIT_2).

Het keuzeblad opende op de telefoon onzichtbaar achter het mandje (blad 60, mandje 92). De
volgorde ligt nu vast in static/css/kassa/lagen.css; deze tests bewaken die volgorde en dat
niemand er een vast getal naast zet.
"""

from __future__ import annotations

import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase, override_settings

from core.test_base import MadeFlowTestCase
from kassa.tests_korting_verkooppaden import _kassier

_BASIS = Path(settings.BASE_DIR)
_CSS = _BASIS / "static/css/kassa"


def _ladder() -> dict[str, int]:
    tekst = (_CSS / "lagen.css").read_text()
    return {naam: int(waarde) for naam, waarde in re.findall(r"--k-z-([\w-]+):\s*(\d+);", tekst)}


def _z_van(pad: Path, selector: str) -> str:
    """De z-index-waarde in het eerste blok van `selector` in `pad` dat er een zet."""
    for blok in re.findall(re.escape(selector) + r"\s*\{([^}]*)\}", pad.read_text()):
        z = re.search(r"z-index:\s*([^;]+);", blok)
        if z:
            return z.group(1).strip()
    raise AssertionError(f"geen z-index voor {selector} in {pad.name}")


class LagenladderTests(SimpleTestCase):
    def test_keuzeblad_boven_mandje_en_vensters(self) -> None:
        z = _ladder()
        for lager in ("mandje-achter", "mandje", "tafels", "tafels-balk", "venster"):
            with self.subTest(lager=lager):
                self.assertGreater(z["blad"], z[lager])

    def test_meldingen_boven_het_blad(self) -> None:
        # Misbruik: een melding of terugmelding mag nooit onder het open blad vallen.
        z = _ladder()
        for hoger in ("losse-verkoop", "melding", "terugmelding"):
            with self.subTest(hoger=hoger):
                self.assertGreater(z[hoger], z["blad"])

    def test_lagen_gebruiken_de_tokens(self) -> None:
        shell = _BASIS / "kassa/templates/kassa/_shell_styles.html"
        for pad, selector, token in (
            (_CSS / "keuzeblad.css", ".k-blad-scrim", "blad"),
            (shell, ".k-verkoop .pos-summary", "mandje"),
            (shell, ".k-cart-backdrop", "mandje-achter"),
            (_CSS / "cluster_b.css", ".k-modal-overlay", "venster"),
            (_CSS / "cluster_b.css", ".k-retour-overlay", "venster-achter"),
            (_CSS / "vrije_verkoop.css", ".free-panel", "losse-verkoop"),
            (_CSS / "offline.css", ".offline-balk", "melding"),
            (_CSS / "reserveringsmelding.css", ".rm-overlay", "melding"),
            (_CSS / "bonprinter.css", ".k-bonprinter-gemeld", "terugmelding"),
        ):
            with self.subTest(selector=selector):
                self.assertEqual(_z_van(pad, selector), f"var(--k-z-{token})")

    def test_geen_vaste_overlaagnummers_meer(self) -> None:
        # Lagen boven de panelen (>= 60) horen in de ladder, niet als los getal in een bestand.
        for pad in sorted(_CSS.glob("*.css")):
            if pad.name == "lagen.css":
                continue
            for getal in re.findall(r"z-index:\s*(\d+)", pad.read_text()):
                with self.subTest(bestand=pad.name, getal=getal):
                    self.assertLess(int(getal), 60)


@override_settings(ALLOWED_HOSTS=["*"])
class LagenladderShellTests(MadeFlowTestCase):
    kassa_host: str

    def test_shell_laadt_de_ladder_voor_de_lagen(self) -> None:
        kassa = _kassier(self, "kassalagen")
        html = kassa.get("/", HTTP_HOST=self.kassa_host).content.decode()
        self.assertIn("css/kassa/lagen.css", html)
        self.assertLess(html.index("css/kassa/lagen.css"), html.index("css/kassa/keuzeblad.css"))

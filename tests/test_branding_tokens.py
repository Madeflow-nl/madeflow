"""Bewaakt dat tekst op een huisstijlvlak leesbaar blijft.

Aanleiding (8 sep 2026): op elk vlak met de accentkleur stond de tekst wit,
via een kleurnaam die nooit bestaan heeft (``--color-accent-text``). Een
``var()`` met een onbekende naam valt stil terug op zijn fallback, dus dat
bleef altijd ``#fff``. Bij een lichte accentkleur is dat onleesbaar: een
bakkerij met ``#ccbc83`` haalde 1,9 waar 4,5 het minimum is, en 8 van de 13
bakkerijen zaten in diezelfde band. Het raakte de inlogknop, "Bestel
opnieuw", de weekdag-chips en de afmeldknop.

De juiste combinatie is het paar dat ``branding.services.palette`` zelf
berekent: ``--color-button`` als vlak met ``--color-text-button`` als tekst.
Dat paar is per constructie minimaal 4,5, ook waar het knopvlak daarvoor van
de accentkleur moet afwijken.

Deze test bewaakt drie dingen, over de hele codebase:

1. ``--color-accent-text`` is dood en komt niet terug.
2. Geen enkel CSS-blok zet vaste lichte tekst op een accentvlak.
3. Elk token dat de tokentabel in DESIGN_SYSTEM.md noemt wordt ook echt
   geinjecteerd. Daar lag de wortel: die tabel noemde een naam die niet
   bestond, en wie hem volgde bouwde de bug na.

De klantkant ging eerst (commit 6c09eaa30), backoffice, kassa en onboarding
volgden in dezelfde ronde. Dat kon veilig omdat ``--color-button`` alleen
van ``--color-accent`` afwijkt in de 4,1% van de kleurruimte waar het accent
zelf geen 4,5 haalt; geen van de 13 bakkerijen op prod zit daarin, dus de
vlakken houden hun kleur en alleen de tekst draait mee.
"""

from __future__ import annotations

import re
from pathlib import Path
from unittest import skipUnless

from django.test import SimpleTestCase

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Alle mappen met eigen opmaak: webshop, backoffice, kassa, onboarding en de
# gedeelde templates. Niet node_modules of build-output.
OPMAAK = (
    "static/css/",
    "static/webshop/",
    "static/onboarding/",
    "shop/templates/",
    "templates/",
    "kassa/templates/",
)

DOOD_TOKEN = "--color-accent-text"

CSS_BLOK = re.compile(r"\{([^{}]*)\}", re.S)
ACCENT_VLAK = re.compile(r"background(?:-color)?\s*:[^;]*var\(--color-accent[,)]")
VASTE_LICHTE_TEKST = re.compile(r"(?<!-)color\s*:\s*(?:#fff\b|#ffffff\b|white\b)", re.I)

HULP = (
    "Gebruik var(--color-button) als vlak met var(--color-text-button) als tekst. "
    "Dat paar berekent branding zelf op minimaal 4,5 contrast; de accentkleur "
    "met vaste witte tekst haalt dat bij een lichte huisstijl niet."
)


def _opmaak_bestanden() -> list[Path]:
    """Alle CSS- en HTML-bestanden met eigen opmaak.

    Loopt over de mappen zelf in plaats van over ``git ls-files``: deze
    prefixen bevatten geen node_modules of build-output, dus een subprocess
    levert hier niets op behalve traagheid.
    """
    gevonden: list[Path] = []
    for prefix in OPMAAK:
        doel = PROJECT_ROOT / prefix
        if doel.is_file():
            gevonden.append(doel)
            continue
        for patroon in ("*.css", "*.html"):
            gevonden.extend(doel.rglob(patroon))
    return sorted(gevonden)


class DoodTokenBlijftDoodTest(SimpleTestCase):
    def test_geen_enkele_verwijzing_naar_color_accent_text(self) -> None:
        """--color-accent-text bestaat niet en mag niet terugkeren."""
        gevonden = [
            f"{pad.relative_to(PROJECT_ROOT)}:{nr}"
            for pad in _opmaak_bestanden()
            for nr, regel in enumerate(pad.read_text(encoding="utf-8").split("\n"), 1)
            if DOOD_TOKEN in regel
        ]
        self.assertEqual(
            gevonden,
            [],
            f"{DOOD_TOKEN} is een kleurnaam die branding nooit levert, dus hij valt "
            f"stil terug op zijn fallback. Gevonden op: {gevonden}. {HULP}",
        )

    def test_branding_levert_het_vervangende_paar_wel(self) -> None:
        """Vangnet: de vervanging moet zelf geen tweede fantoom-token zijn."""
        bron = (PROJECT_ROOT / "branding" / "views.py").read_text(encoding="utf-8")
        for token in ("--color-button", "--color-text-button"):
            self.assertIn(
                f"{token}:",
                bron,
                f"{token} wordt niet door branding/views.py geinjecteerd; zonder "
                "die definitie is de fix net zo stil kapot als de bug.",
            )


@skipUnless(
    (PROJECT_ROOT / "docs" / "reference" / "DESIGN_SYSTEM.md").is_file(),
    "docs staan niet in de runtime-image; deze test draait op de ontwikkelmachine",
)
class DesignSystemNoemtBestaandeTokensTest(SimpleTestCase):
    """De tokentabel in DESIGN_SYSTEM.md is waar de bug vandaan kwam.

    Die tabel noemde ``--color-button-text`` terwijl branding
    ``--color-text-button`` levert. Wie de documentatie volgde kreeg dus een
    naam die nergens bestond, en verzon daar varianten op. Zolang de tabel de
    bron van waarheid heet, moet hij ook kloppen.
    """

    TABEL_REGEL = re.compile(r"^\|\s*`(--color-[a-z0-9-]+)`\s*\|", re.M)

    def test_elk_token_in_de_tokentabel_wordt_ook_geinjecteerd(self) -> None:
        doc = (PROJECT_ROOT / "docs" / "reference" / "DESIGN_SYSTEM.md").read_text(encoding="utf-8")
        bron = (PROJECT_ROOT / "branding" / "views.py").read_text(encoding="utf-8")

        genoemd = self.TABEL_REGEL.findall(doc)
        self.assertGreater(len(genoemd), 10, "tokentabel niet gevonden of leeggelopen")

        ontbreekt = sorted({t for t in genoemd if f"{t}:" not in bron})
        self.assertEqual(
            ontbreekt,
            [],
            f"DESIGN_SYSTEM.md noemt tokens die branding/views.py niet levert: "
            f"{ontbreekt}. Een var() met zo'n naam valt stil terug op zijn fallback, "
            "dus de documentatie stuurt de volgende lezer een bug in.",
        )


# Kleurnamen die nergens gedefinieerd zijn maar overal een fallback meekrijgen,
# dus werken zonder tenant-kleur. Ze mogen blijven staan tot iemand ze bewust
# omzet; wat NIET mag is een nieuwe naam erbij. De drie rgb-varianten kunnen
# sowieso niet naar een gewoon token: die verwachten "59, 130, 246" en branding
# levert hex.
FANTOOM_WERKLIJST = {
    "--color-accent-hover",
    "--color-danger-bg",
    "--color-danger-tint",
    "--color-error-bg",
    "--color-error-light",
    "--color-error-rgb",
    "--color-primary-rgb",
    "--color-success-bg",
    "--color-surface-alt",
    "--color-text-faint",
    "--color-warning-border",
    "--color-warning-light-bg",
    "--color-warning-rgb",
}

TOKEN_DEFINITIE = re.compile(r"(--color-[a-z0-9-]+)\s*:")
TOKEN_KAAL = re.compile(r"var\(\s*(--color-[a-z0-9-]+)\s*\)")
TOKEN_MET_FALLBACK = re.compile(r"var\(\s*(--color-[a-z0-9-]+)\s*,")


def _bekende_tokens() -> set[str]:
    """Elke kleurnaam die iets oplevert: uit branding of lokaal gedefinieerd."""
    bron = (PROJECT_ROOT / "branding" / "views.py").read_text(encoding="utf-8")
    bekend = set(TOKEN_DEFINITIE.findall(bron))
    for pad in _opmaak_bestanden():
        bekend |= set(TOKEN_DEFINITIE.findall(pad.read_text(encoding="utf-8")))
    return bekend


class GeenOnbekendeKleurnamenTest(SimpleTestCase):
    """Een var() met een onbekende naam levert niets op.

    Met fallback krijg je een vaste kleur die niet met de huisstijl meebeweegt;
    zonder fallback valt de property helemaal weg. Dat laatste is hoe deze bug
    zo lang onzichtbaar bleef.
    """

    def test_geen_enkele_kaal_gebruikte_kleurnaam_valt_weg(self) -> None:
        bekend = _bekende_tokens()
        weggevallen: list[str] = []
        for pad in _opmaak_bestanden():
            tekst = pad.read_text(encoding="utf-8")
            for m in TOKEN_KAAL.finditer(tekst):
                if m.group(1) not in bekend:
                    nr = tekst[: m.start()].count("\n") + 1
                    weggevallen.append(f"{pad.relative_to(PROJECT_ROOT)}:{nr} {m.group(1)}")

        self.assertEqual(
            weggevallen,
            [],
            "Deze var() heeft geen definitie en geen fallback, dus de property "
            f"valt stil weg: {weggevallen}. Gebruik een naam die branding/views.py "
            "echt injecteert.",
        )

    def test_er_komen_geen_nieuwe_onbekende_kleurnamen_bij(self) -> None:
        bekend = _bekende_tokens()
        gevonden: set[str] = set()
        for pad in _opmaak_bestanden():
            tekst = pad.read_text(encoding="utf-8")
            for patroon in (TOKEN_KAAL, TOKEN_MET_FALLBACK):
                gevonden |= {t for t in patroon.findall(tekst) if t not in bekend}

        nieuw = sorted(gevonden - FANTOOM_WERKLIJST)
        self.assertEqual(
            nieuw,
            [],
            f"Nieuwe kleurnamen die nergens gedefinieerd zijn: {nieuw}. Ze leunen "
            "dan op hun fallback en bewegen niet mee met de huisstijl. Gebruik een "
            "bestaande naam, of voeg het token toe aan branding/views.py.",
        )

    def test_de_werklijst_bevat_geen_opgeloste_namen_meer(self) -> None:
        """Krimpt de lijst, dan moet hij ook echt krimpen."""
        bekend = _bekende_tokens()
        nog_gebruikt: set[str] = set()
        for pad in _opmaak_bestanden():
            tekst = pad.read_text(encoding="utf-8")
            for patroon in (TOKEN_KAAL, TOKEN_MET_FALLBACK):
                nog_gebruikt |= set(patroon.findall(tekst))

        overbodig = sorted(FANTOOM_WERKLIJST - nog_gebruikt - bekend)
        self.assertEqual(
            overbodig,
            [],
            f"Deze namen staan op de werklijst maar worden nergens meer gebruikt: "
            f"{overbodig}. Haal ze uit FANTOOM_WERKLIJST.",
        )


class GeenVasteWitteTekstOpAccentvlakTest(SimpleTestCase):
    def test_geen_enkel_blok_zet_vaste_lichte_tekst_op_een_accentvlak(self) -> None:
        overtredingen: list[str] = []
        for pad in _opmaak_bestanden():
            tekst = pad.read_text(encoding="utf-8")
            for blok in CSS_BLOK.finditer(tekst):
                inhoud = blok.group(1)
                if ACCENT_VLAK.search(inhoud) and VASTE_LICHTE_TEKST.search(inhoud):
                    nr = tekst[: blok.start()].count("\n") + 1
                    overtredingen.append(f"{pad.relative_to(PROJECT_ROOT)}:{nr}")

        self.assertEqual(
            overtredingen,
            [],
            f"Vaste lichte tekst op een accentvlak is onleesbaar zodra een bakkerij "
            f"een lichte huisstijlkleur kiest. Gevonden op: {overtredingen}. {HULP}",
        )

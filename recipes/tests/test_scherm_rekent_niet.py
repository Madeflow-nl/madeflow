"""Slot 3 tegen terugkeer: het receptscherm rekent niet zelf (COMMIT_15, ADR-0027, R9d, ADR-0028).

Elk getal dat het receptscherm toont komt van de server: het rekenblad van de opgeslagen vorm, of
tijdens het wijzigen het voorbeeld van de getypte wijzigingen (``recept_getypt``). Deze test faalt
op elke rekenregel (``*``, ``/``, ``+`` of ``-`` tussen twee waarden) op een regel die een naam met
gram, pct, percentage, verlies, loss, factor, schaal, meel, flour, batch, stuk of weight draagt, in
de scherm-JS (``static/js/sheets/``, ook de gebouwde bundel) en in de receptsjablonen.

Wat nog rekent staat hieronder per bestand en functie, elk met een eigenaar en een reden: alleen
de weergave (een getal van de server omrekenen naar kg, een tekst, een ander aantal of een zin in
het gevolgkader; eigenaar R10). De terugval naar de oude invoer (R7c) is weg sinds het plan oude
invoer weg (O7/O8): het scherm stuurt elke wijziging naar de server en bouwt geen opslag-payload.
Een uitzondering die niet meer nodig is laat de test ook falen: haal hem dan weg.
"""

from __future__ import annotations

import re
import tempfile
from collections.abc import Iterator
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase
from django.urls import NoReverseMatch, reverse

BASIS = Path(settings.BASE_DIR)
SCHERM = BASIS / "static" / "js" / "sheets"
BUNDEL = SCHERM / "recipe-detail.bundle.js"
SJABLONEN = BASIS / "templates" / "recipes"

# Naam -> patroon dat in geen enkel schermbestand (en niet in de bundel) mag staan.
VERBODEN = {
    "POST naar het oude rekenendpoint": re.compile(r"/recipes/api/calculate/['\"]"),
    "eigen rekenpayload": re.compile(r"\bbuildCalculatePayload\b"),
    "eigen rekenronde": re.compile(r"\bcalcMixin\b"),
    "grammen van een eigen rekenronde op de kaarten": re.compile(r"\bapplyEngineGrams\b"),
    "tak op de oude schakelaar": re.compile(r"\brekenblad_aan\b|_rekenbladAan\b|RekenbladAan\b"),
    "oude producten-lijst naast het rekenblad": re.compile(r"\bmaak_producten\b"),
    # Plan oude invoer weg (O8/O9): het scherm stuurt alleen de lijst getypte wijzigingen; de oude
    # invoer (structuur, productie, nieuw) blijft op de server voor harnas en import.
    "oude opslag-payload naar de server": re.compile(
        r"\bbuild(?:Save|Structure|Production|Create)Payload\b|\bmodified_child_recipes\b"
        r"|\b(?:body|payload)\.(?:structuur|productie|nieuw)\b|\bopslagSchaal\b"
        r"|\bproefOpslaanBody\b|\bcollectModifiedChildren\b"
    ),
}

# --- Slot 3: rekenregels ----------------------------------------------------------------------

_NAAM = re.compile(r"[A-Za-z_$][\w$]*")
_REKENNAAM = re.compile(
    r"gram|pct|percentage|verlies|loss|factor|schaal|meel|flour|batch|stuk|weight", re.I
)
_TEKST = re.compile(r"'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"|`(?:\\.|[^`\\])*`")
_REGEX = re.compile(r"([(=,:!&|?;{]\s*)/(?![/*])(?:\\.|\[[^\]\n]*\]|[^/\\\n])+/[gimsuy]*")
_REKEN = re.compile(r"(?<![+\-*/=!<>&|])[\w$)\]]\s*[*/+-](?![=+\-*/])\s*[\w$(.]")
_FUNCTIE = re.compile(
    r"^\s*(?:async\s+)?function\s*\*?\s*([\w$]+)"
    r"|^\s*([\w$]+)\s*:\s*(?:async\s+)?function\b"
    r"|^\s*(?:var|let|const)\s+([\w$]+)\s*=\s*(?:async\s+)?function\b"
)
_ATTRIBUUT = re.compile(r'(?:x-[\w.:-]+|:[\w.-]+|@[\w.-]+)="([^"]*)"')

WEERGAVE = "weergave: een getal van de server omgerekend voor het scherm (geen opslag)"

# (bestand, functie) -> (eigenaar, reden). Geen bestand als geheel: elke functie apart.
UITZONDERINGEN: dict[tuple[str, str], tuple[str, str]] = {
    ("recipe-detail/batchkop.js", "leesBatch"): ("R10", "invoer lezen: getypte kg naar gram"),
    ("recipe-detail/gevolg.js", "batchZinnen"): (
        "R10",
        "gevolgkader: deeg en stuks voor en na als zin (getallen van de server; geen opslag)",
    ),
    ("recipe-detail/gevolg.js", "meetKaarten"): (
        "R10",
        "meelregel en gevolgkader: meel, water en hydratatie opgeteld uit de getallen van de server",
    ),
    ("recipe-detail/gevolg.js", "tekst"): ("R10", WEERGAVE + " (gevolgzin bij N keer het recept)"),
    ("recipe-detail/terug.js", "wasVan"): ("R10", WEERGAVE + " (was-waarde bij N keer het recept)"),
    ("recipe-detail/kop.js", "verliesTekst"): ("R10", WEERGAVE + " (verliesfactor als %)"),
    ("recipe-detail/over.js", "leeg"): ("R10", "tekst aan elkaar (+), geen rekenregel"),
    ("recipe-detail/maak.js", "maakUitleg"): ("R10", "voorbeeldzin (aantal + 1), geen opslag"),
    ("recipe-detail/schermgram.js", "gewichtGetal"): ("R10", WEERGAVE + " (g naar kg)"),
    ("recipe-detail/schermgram.js", "metGram"): ("R10", "invoer lezen: getypte kg naar gram"),
    ("recipe-detail/versie-vergelijk.js", "_vglRij"): ("R10", WEERGAVE + " (versie naast nu)"),
    ("recipe-detail/versie-vergelijk.js", "_vglSectie"): ("R10", WEERGAVE + " (versie naast nu)"),
    ("recipe-detail/versie-vergelijk.js", "_vglWg"): (
        "R10",
        WEERGAVE + " (versie naast nu bij N keer het recept; VOOR_PO punt 9)",
    ),
    ("recipe-detail/versie-vergelijk.js", "gelijk"): ("R10", WEERGAVE + " (versie naast nu)"),
    ("recipe-detail/versie-vergelijk.js", "vergelijkGram"): ("R10", WEERGAVE + " (versie)"),
    ("recipe-detail/versie-vergelijk.js", "vergelijkOnderdeel"): ("R10", WEERGAVE + " (versie)"),
    ("recipe-detail/versie-vergelijk.js", "verschilTekst"): ("R10", WEERGAVE + " (verschil)"),
    # De weergave voor N keer het recept komt van de server (besluit productowner 9 dec 2026,
    # rekenblad_weergave.py), ook typen bij Nx (de server deelt door N): weergave.js rekent niets.
}

# (sjabloon, stuk van de expressie) -> (eigenaar, reden).
UITZONDERINGEN_SJABLOON: dict[tuple[str, str], tuple[str, str]] = {
    ("_qv_recipe.html", "b[1] - a[1]"): ("R10", "sorteren op gewicht, geen rekenregel"),
}


def _zonder_tekst(regel: str) -> str:
    """De regel zonder strings, regex-letterlijken en commentaar (die rekenen niet)."""
    regel = _REGEX.sub(r'\1""', _TEKST.sub('""', regel))
    return re.sub(r"//.*$", "", regel)


def _rekent(code: str) -> bool:
    return bool(_REKEN.search(code)) and any(_REKENNAAM.search(n) for n in _NAAM.findall(code))


def _js_regels(tekst: str) -> Iterator[tuple[int, str, str]]:
    """(regelnummer, functie, code) per regel; blokcommentaar en JSDoc overgeslagen."""
    functie = "(bestand)"
    blok = False
    for nr, regel in enumerate(tekst.splitlines(), 1):
        code = regel
        if blok:
            if "*/" not in code:
                continue
            code, blok = code.split("*/", 1)[1], False
        code = _zonder_tekst(code)
        while "/*" in code:
            voor, na = code.split("/*", 1)
            if "*/" in na:
                code = voor + na.split("*/", 1)[1]
            else:
                code, blok = voor, True
        if code.lstrip().startswith("*"):
            continue
        if m := _FUNCTIE.match(code):
            functie = next(g for g in m.groups() if g)
        yield nr, functie, code


def rekenplekken_js(map_: Path) -> dict[tuple[str, str], list[int]]:
    """(bestand, functie) -> regelnummers met een rekenregel, voor alle JS onder *map_*."""
    uit: dict[tuple[str, str], list[int]] = {}
    for pad in sorted(map_.rglob("*.js")):
        if pad.name.endswith(".bundle.js"):
            continue
        naam = str(pad.relative_to(map_))
        for nr, functie, code in _js_regels(pad.read_text(encoding="utf-8")):
            if _rekent(code):
                uit.setdefault((naam, functie), []).append(nr)
    return uit


def rekenplekken_sjabloon(map_: Path) -> dict[tuple[str, str], list[int]]:
    """(sjabloon, expressie) -> regelnummers: Alpine-expressies die rekenen."""
    uit: dict[tuple[str, str], list[int]] = {}
    for pad in sorted(map_.rglob("*.html")):
        naam = str(pad.relative_to(map_))
        for nr, regel in enumerate(pad.read_text(encoding="utf-8").splitlines(), 1):
            for m in _ATTRIBUUT.finditer(re.sub(r"\{\{.*?\}\}|\{%.*?%\}", "", regel)):
                expressie = m.group(1).replace("&#39;", "'")
                if _rekent(_zonder_tekst(expressie)):
                    uit.setdefault((naam, expressie), []).append(nr)
    return uit


def _sjabloon_uitzondering(sleutel: tuple[str, str]) -> tuple[str, str] | None:
    naam, expressie = sleutel
    for bestand, stuk in UITZONDERINGEN_SJABLOON:
        if bestand == naam and stuk in expressie:
            return bestand, stuk
    return None


def _treffers(pad: Path) -> list[str]:
    tekst = pad.read_text(encoding="utf-8")
    return [naam for naam, patroon in VERBODEN.items() if patroon.search(tekst)]


class SchermRekentNietTests(SimpleTestCase):
    def test_geen_schermbestand_rekent_zelf(self) -> None:
        bestanden = [p for p in SCHERM.rglob("*.js") if not p.name.endswith(".bundle.js")]
        self.assertTrue(bestanden)
        fout = {str(p.relative_to(settings.BASE_DIR)): t for p in bestanden if (t := _treffers(p))}
        self.assertEqual(fout, {})

    def test_de_bundel_is_opnieuw_gebouwd(self) -> None:
        """De bundel staat in git: na een wijziging ``npm run build:recipe-detail``."""
        self.assertEqual(_treffers(BUNDEL), [])

    def test_de_oude_endpoints_bestaan_niet_meer(self) -> None:
        for naam, args in (
            ("recipes:api_recipe_calculate", []),
            ("recipes:api_recipe_update", [1]),
        ):
            with self.subTest(naam), self.assertRaises(NoReverseMatch):
                reverse(naam, args=args)

    def test_het_endpoint_voor_de_lijst_en_het_productformulier_blijft(self) -> None:
        self.assertEqual(
            reverse("recipes:api_recipe_calculate_by_id", args=[7]), "/recipes/api/calculate/7/"
        )

    def test_de_payloadvertaler_van_het_scherm_is_weg(self) -> None:
        calc = Path(settings.BASE_DIR) / "recipes" / "services" / "calc"
        self.assertFalse((calc / "payload_dict.py").exists())
        from recipes.services import recipe_calc

        self.assertFalse(hasattr(recipe_calc, "calculate_from_payload"))


class Slot3Tests(SimpleTestCase):
    """Slot 3: geen rekenregel in de scherm-JS en de receptsjablonen buiten de lijst."""

    def test_geen_rekenregel_buiten_de_uitzonderingen(self) -> None:
        nieuw = {
            f"static/js/sheets/{b}:{nrs[0]} ({f})": nrs
            for (b, f), nrs in rekenplekken_js(SCHERM).items()
            if (b, f) not in UITZONDERINGEN
        }
        self.assertEqual(nieuw, {}, "rekenregel in het scherm: naar de server, of uitzondering")

    def test_geen_overbodige_uitzondering(self) -> None:
        nodig = set(rekenplekken_js(SCHERM))
        overbodig = sorted(f"{b} ({f})" for b, f in UITZONDERINGEN if (b, f) not in nodig)
        self.assertEqual(overbodig, [], "deze functie rekent niet meer: haal de uitzondering weg")

    def test_elke_uitzondering_heeft_eigenaar_en_reden(self) -> None:
        for sleutel, (eigenaar, reden) in {**UITZONDERINGEN, **UITZONDERINGEN_SJABLOON}.items():
            with self.subTest(sleutel):
                # Geen terugval (R7c) meer: alleen weergave (plan oude invoer weg, O8).
                self.assertEqual(eigenaar, "R10")
                self.assertTrue(reden.strip())

    def test_sjablonen_rekenen_niet(self) -> None:
        plekken = rekenplekken_sjabloon(SJABLONEN)
        nieuw = {
            f"templates/recipes/{n}:{nrs[0]}": e
            for (n, e), nrs in plekken.items()
            if _sjabloon_uitzondering((n, e)) is None
        }
        self.assertEqual(nieuw, {})
        gebruikt = {_sjabloon_uitzondering(s) for s in plekken}
        self.assertEqual(set(UITZONDERINGEN_SJABLOON) - gebruikt, set())

    def test_de_bundel_rekent_niet_buiten_de_uitzonderingen(self) -> None:
        """Zelfde patroon op de gebouwde bundel: elke functie die er rekent staat op de lijst
        (anders is hij niet opnieuw gebouwd, of rekent er iets nieuws)."""
        # esbuild hernoemt een dubbele naam met een volgnummer (leeg -> leeg2).
        functies = {f for _b, f in UITZONDERINGEN}
        bundel = {
            re.sub(r"\d+$", "", f)
            for _nr, f, code in _js_regels(BUNDEL.read_text(encoding="utf-8"))
            if _rekent(code)
        }
        self.assertEqual(sorted(bundel - functies - {"(bestand)"}), [])

    def test_de_snelle_weergave_neemt_het_procent_van_de_server(self) -> None:
        tekst = (SJABLONEN / "_qv_recipe.html").read_text(encoding="utf-8")
        self.assertIn("qvCalc?.pcts?.[name]", tekst)
        self.assertNotIn("qvCalc.flourTotal * 100", tekst)

    def test_het_slot_gaat_af_op_een_nieuwe_rekenregel(self) -> None:
        """Test in de test: een tijdelijk bestand met ``gram * schaal`` laat het slot afgaan."""
        with tempfile.TemporaryDirectory() as map_:
            pad = Path(map_) / "nieuw.js"
            pad.write_text(
                "// gram * schaal in commentaar telt niet\n"
                "var tekst = 'gram * schaal';\n"
                "function schaal(gram, schaal) {\n"
                "    return gram * schaal;\n"
                "}\n",
                encoding="utf-8",
            )
            self.assertEqual(rekenplekken_js(Path(map_)), {("nieuw.js", "schaal"): [4]})
            sjabloon = Path(map_) / "x.html"
            sjabloon.write_text('<span x-text="ing.gram * schaal"></span>\n', encoding="utf-8")
            self.assertEqual(
                list(rekenplekken_sjabloon(Path(map_))), [("x.html", "ing.gram * schaal")]
            )

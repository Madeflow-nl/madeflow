"""Slot van R16h (ADR-0028; niet slot 3 van R9d): niemand leest het stuksgewicht van het recept nog.

Het stuksgewicht van het recept (``Recipe.final_weight``, in de JS-state ``finalWeight``) is sinds
R16 geen invoer en geen rekenbron meer: per stuk rekent het product, per batch ``batch_g``. De test
zoekt het woord (``final_weight`` of ``finalWeight``, als heel woord: ``derive_final_weight`` telt
niet) in elk ``.py``-, ``.js``- en ``.html``-bestand buiten tests, migraties, documentatie en de
gebouwde bundels. Een treffer buiten de uitzonderingslijst faalt; een uitzondering zonder treffer
ook (de lijst krimpt mee). Elke uitzondering heeft een reden; wie weg moet, noemt de commit.

Het veld zelf gaat in een aparte migratie na de release van trein R2 weg; dan krimpt deze lijst tot
het model en de migraties.
"""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

from core.test_base import INTERNE_CHECKOUT

WOORD = re.compile(r"\b(final_weight|finalWeight)\b")
SOORTEN = (".py", ".js", ".html")
OVERSLAAN = frozenset(
    {
        "node_modules",
        ".venv",
        "venv",
        ".git",
        "migrations",
        "tests",
        "tests-browser",
        "docs",
        "staticfiles",
        "test-results",
    }
)

_SCHRIJVER = "de schrijver: zet of kopieert het afgeleide veld zolang het bestaat (R16 G5)"
_KOP = "zet het veld bij aanmaken of kopiëren van inhoud (seed, golden, demo, kopie); geen lezer"
_R9 = "terugval naar de oude invoer (state finalWeight); eigenaar R7c, weg met de terugval (R9d)"
_R7C = "oude weg voor een deeg dat niet eenduidig is en de vulling zonder batch_g; eigenaar R7c"

UITZONDERINGEN: dict[str, str] = {
    "recipes/models.py": "het veld zelf (weg in een migratie na de release van trein R2)",
    "recipes/admin.py": "alleen-lezen kolom in de beheeromgeving zolang het veld bestaat",
    "recipes/services/batch_yield.py": "de afleiding (derive_final_weight) en het herleiden na een "
    "verlieswijziging (herleid_batch_stuksgewichten)",
    "recipes/services/calc/schrijf.py": _SCHRIJVER,
    "recipes/services/calc/stand.py": f"{_SCHRIJVER}; leest het stuk van een oude snapshot (K21)",
    "recipes/services/calc/pas_toe/lezen.py": f"{_SCHRIJVER} (Vorm.stuk)",
    "recipes/services/calc/pas_toe/vorm.py": f"{_SCHRIJVER} (Vorm.stuk, uitleg)",
    "recipes/services/calc/pas_toe/herstel.py": "de snapshotlezer voor oude snapshots (K21)",
    "recipes/services/recept_versie.py": "oude snapshots dragen het stuk: kern en lijst negeren het",
    "recipes/services/recipe_create.py": _SCHRIJVER,
    "recipes/services/recipe_update.py": _SCHRIJVER,
    "recipes/services/recipe_structure_update.py": _SCHRIJVER,
    "recipes/services/structuur_oude_weg.py": f"{_SCHRIJVER}; {_R7C}",
    "recipes/services/recept_aanmaken.py": _SCHRIJVER,
    "recipes/services/recipe_duplicate.py": _KOP,
    "recipes/services/variant_maken.py": _KOP,
    "recipes/services/variantgewicht.py": _R7C,
    "recipes/services/doeldeeg.py": f"alleen voor variantgewicht; {_R7C}",
    "recipes/services/calc/batch_vullen.py": _R7C,
    "recipes/views/recipe_read.py": "detail voor load.js en index.js (terugval); eigenaar R7c",
    "recipes/management/commands/import_recipes.py": "leest een oud exportbestand met een stuk (R16c)",
    "recipes/management/commands/load_golden_recipes.py": _KOP,
    "recipes/management/commands/seed_recipes.py": _KOP,
    "core/management/commands/seed_demo_data.py": _KOP,
    "core/services/_fictieve_demo_catalog.py": _KOP,
    "api/agent_domeinen/recepten.py": "melding bij het oude veld van de agent (R16d), geen lezer",
    "scripts/kopie_productie.py": "kopieert de kolom zolang hij bestaat (R10)",
    "static/js/sheets/common/load.js": _R9,
    "static/js/sheets/common/state.js": _R9,
    "static/js/sheets/recipe-detail/index.js": _R9,
    "static/js/sheets/recipe-detail/terug.js": _R9,
    "static/js/sheets/recipe-detail/typuitleg.js": _R9,
}


def _overslaan(bestand: str) -> bool:
    return (
        not bestand.endswith(SOORTEN)
        or bestand.startswith(("test_", "tests_"))
        or bestand in ("tests.py", "conftest.py")
        or bestand.endswith((".bundle.js", ".min.js"))
    )


def lezers(basis: Path) -> set[str]:
    """De bestanden onder *basis* die het woord bevatten (relatief, met ``/``)."""
    uit: set[str] = set()
    for map_, mappen, bestanden in os.walk(basis):
        mappen[:] = [m for m in mappen if m not in OVERSLAAN and not m.startswith(".")]
        for bestand in bestanden:
            if _overslaan(bestand):
                continue
            pad = Path(map_) / bestand
            try:
                tekst = pad.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            if WOORD.search(tekst):
                uit.add(pad.relative_to(basis).as_posix())
    return uit


class GeenLezerVanFinalWeightTests(SimpleTestCase):
    gevonden: set[str]

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.gevonden = lezers(Path(settings.BASE_DIR))

    def test_geen_nieuwe_lezer_van_het_stuksgewicht(self) -> None:
        nieuw = sorted(self.gevonden - set(UITZONDERINGEN))
        self.assertEqual(
            nieuw, [], "Lees de batch (batch_g) of het productgewicht, of zet het op de lijst."
        )

    def test_de_uitzonderingslijst_krimpt_mee(self) -> None:
        # In de open versie ontbreken eigen scripts en private apps; die uitzonderingen tellen daar niet.
        uitzonderingen = {
            pad: waarde
            for pad, waarde in UITZONDERINGEN.items()
            if INTERNE_CHECKOUT or (Path(settings.BASE_DIR) / pad).exists()
        }
        overbodig = sorted(set(uitzonderingen) - self.gevonden)
        self.assertEqual(overbodig, [], "Haal deze uitzonderingen weg: ze lezen het niet meer.")

    def test_elke_uitzondering_heeft_een_reden(self) -> None:
        for pad, reden in UITZONDERINGEN.items():
            self.assertTrue(reden.strip(), pad)

    def test_een_nieuwe_lezer_laat_het_slot_falen(self) -> None:
        with tempfile.TemporaryDirectory() as map_:
            basis = Path(map_)
            (basis / "winkel").mkdir()
            (basis / "winkel" / "nieuw.py").write_text("def f(r):\n    return r.final_weight\n")
            (basis / "winkel" / "scherm.js").write_text("var x = this.finalWeight;\n")
            (basis / "winkel" / "kop.html").write_text("{{ recipe.final_weight }}\n")
            (basis / "winkel" / "ok.py").write_text("from x import derive_final_weight\n")
            (basis / "winkel" / "app.bundle.js").write_text("finalWeight\n")
            (basis / "tests").mkdir()
            (basis / "tests" / "test_x.py").write_text("final_weight\n")

            self.assertEqual(
                lezers(basis), {"winkel/nieuw.py", "winkel/scherm.js", "winkel/kop.html"}
            )

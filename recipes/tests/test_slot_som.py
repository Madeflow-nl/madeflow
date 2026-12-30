"""Slot 1, de som (ADR-0028): buiten ``recipes/services/calc/`` roept niemand de motor zelf aan.

Wie grammen wil, vraagt ``bereken``. De test leest elk ``.py``-bestand buiten tests, migraties en
``recipes/services/calc/`` (AST, dus geen treffers in commentaar) op aanroepen van de vier namen
hieronder. Een treffer buiten de uitzonderingslijst faalt; een uitzondering die de namen niet meer
gebruikt ook (de lijst krimpt mee). Elke uitzondering heeft een reden en de commit die hem weghaalt.
"""

from __future__ import annotations

import ast
import tempfile
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

NAMEN = frozenset({"build_payload_from_recipe", "compute_full_result", "calculate_components"})
# ``calculate`` alleen als kale naam (``recipe_calc.calculate``); ``X.calculate(...)`` is een
# andere methode (de oude facade ``RecipeCalculationService`` is weg sinds R16f).
KALE_NAMEN = NAMEN | {"calculate"}

UITZONDERINGEN = {
    "recipes/services/recipe_calc.py": "facade (ADR-0007); weg als er geen aanroeper meer is",
    "recipes/services/variantgewicht.py": "gewichtvoorstel variant; R6",
    "recipes/services/recipe_import/review_calc.py": "de import zonder database; eigen plan R15",
    "recipes/services/rekencontrole.py": (
        "meetinstrument: legt de volle motoruitkomst vast (allergenen, declaratie-html) vóór en "
        "na een rekenwijziging; R99"
    ),
    "recipes/services/rekenweg_meting.py": (
        "meetinstrument: meet de motor vooruit naast bereken (R0); R99"
    ),
}

OVERSLAAN = ("node_modules", ".venv", "venv", "migrations", "tests", "tests-browser", ".git")


def aanroepen(bron: str) -> list[str]:
    """De namen uit ``KALE_NAMEN`` die in *bron* worden aangeroepen."""
    gevonden: list[str] = []
    for knoop in ast.walk(ast.parse(bron)):
        if not isinstance(knoop, ast.Call):
            continue
        functie = knoop.func
        if isinstance(functie, ast.Name) and functie.id in KALE_NAMEN:
            gevonden.append(functie.id)
        elif isinstance(functie, ast.Attribute) and functie.attr in NAMEN:
            gevonden.append(functie.attr)
    return gevonden


def treffers(basis: Path) -> dict[str, list[str]]:
    uit: dict[str, list[str]] = {}
    for pad in basis.rglob("*.py"):
        deel = pad.relative_to(basis)
        if any(stuk in OVERSLAAN for stuk in deel.parts[:-1]):
            continue
        if deel.name.startswith(("test_", "tests_")) or deel.name in ("tests.py", "conftest.py"):
            continue
        tekst = deel.as_posix()
        if tekst.startswith("recipes/services/calc/"):
            continue
        namen = aanroepen(pad.read_text(encoding="utf-8"))
        if namen:
            uit[tekst] = namen
    return uit


class SlotSomTests(SimpleTestCase):
    def test_niemand_buiten_calc_roept_de_motor_zelf_aan(self) -> None:
        nieuw = {
            k: v for k, v in treffers(Path(settings.BASE_DIR)).items() if k not in UITZONDERINGEN
        }
        self.assertEqual(nieuw, {}, "Vraag het aan bereken (ADR-0028), of zet het op de lijst.")

    def test_de_uitzonderingslijst_krimpt_mee(self) -> None:
        gevonden = treffers(Path(settings.BASE_DIR))
        overbodig = sorted(set(UITZONDERINGEN) - set(gevonden))
        self.assertEqual(
            overbodig, [], "Haal deze uitzonderingen weg: ze roepen de motor niet meer."
        )

    def test_een_nieuw_bestand_met_de_motor_valt_op(self) -> None:
        with tempfile.TemporaryDirectory() as map_:
            basis = Path(map_)
            (basis / "winkel").mkdir()
            (basis / "winkel" / "nieuw.py").write_text(
                "from recipes.services.calc.integrations import compute_full_result\n"
                "# compute_full_result(x) in commentaar telt niet\n"
                "def f(p):\n    return compute_full_result(p)\n"
            )
            (basis / "winkel" / "netjes.py").write_text(
                "def g(r, v):\n    return Rekenaar.calculate(r, 1)\n"
            )
            self.assertEqual(treffers(basis), {"winkel/nieuw.py": ["compute_full_result"]})

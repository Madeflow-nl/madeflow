"""Slot 2, de opslagregel (ADR-0028, COMMIT_R11d): wie een receptgetal zet, gaat via ``pas_toe``.

De vijf rekenvelden van recept, regel en koppel (``amount_grams``, ``percentage``,
``final_weight``, ``batch_g``, ``rekenwijze``) zet alleen ``recipes/services/calc/pas_toe/`` en
``recipes/services/calc/schrijf.py``; de productvelden (``weight_grams``, ``stuks_per_batch`` en
sinds R14a ``hele_batches``) alleen ``recipes/services/productgewicht.py``. De test leest elk ``.py``-bestand
buiten tests en migraties (AST, dus geen treffers in commentaar) op: een toewijzing aan het
attribuut, het veld als argument van ``create``/``update``/``update_or_create``/``get_or_create`` of
van een modelklasse, in ``update_fields``/``defaults``/``bulk_update``, en ``setattr`` met de naam.

Een treffer buiten de toegestane bestanden en de uitzonderingslijst faalt; een uitzondering die het
veld niet meer zet ook (de lijst krimpt mee). Elke uitzondering heeft een reden en, als hij weg
moet, de commit die hem weghaalt. Een ``ModelSerializer`` of een ``setattr`` met een variabele
ziet de scan niet: die staan in de feature-doc (``docs/features/recept-rekenbron.md``).
"""

from __future__ import annotations

import ast
import os
import tempfile
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

from core.test_base import INTERNE_CHECKOUT

RECEPTVELDEN = frozenset({"amount_grams", "percentage", "final_weight", "batch_g", "rekenwijze"})
PRODUCTVELDEN = frozenset({"weight_grams", "stuks_per_batch", "hele_batches"})
VELDEN = RECEPTVELDEN | PRODUCTVELDEN

SCHRIJVERS = frozenset({"create", "update", "update_or_create", "get_or_create"})
MODELLEN = frozenset({"Recipe", "RecipeIngredient", "RecipeComposition", "Product"})

TOEGESTAAN = {
    "recipes/services/calc/pas_toe/": RECEPTVELDEN,
    "recipes/services/calc/schrijf.py": RECEPTVELDEN,
    "recipes/services/productgewicht.py": PRODUCTVELDEN,
}

_R7C = "vangnet voor een deeg dat niet eenduidig is (oude weg); omzetting per vorm (R7c)"
_KOP = "kop van een nieuw recept; de inhoud gaat daarna via pas_toe (R11a-c)"
_INVOER = "zet een invoerobject, geen model"
_NIEUW_PRODUCT = "nieuw product met gewicht (geen recept, rekent niet); geen wijziging"

UITZONDERINGEN: dict[str, tuple[frozenset[str], str]] = {
    "recipes/services/omzetting_per_vorm.py": (
        frozenset({"amount_grams", "percentage", "batch_g", "rekenwijze"}),
        "omzetting per vorm (R7c): de getallen van het scherm, één keer per recept; daarna één"
        " getal per regel via pas_toe (ZetVorm)",
    ),
    "recipes/services/voorbeeld_geheugen.py": (
        frozenset({"hele_batches", "weight_grams"}),
        "kopie van een product in het geheugen voor het voorbeeld, nooit opgeslagen (R14d)",
    ),
    "recipes/services/recipe_create.py": (
        frozenset({"final_weight", "batch_g", "amount_grams", "percentage"}),
        f"{_KOP}; rij-aanmaak zonder vlag {_R7C}",
    ),
    "recipes/services/recipe_basisdeeg.py": (frozenset({"amount_grams", "percentage"}), _R7C),
    "recipes/services/recipe_duplicate.py": (
        frozenset({"final_weight", "batch_g", "rekenwijze", "amount_grams", "percentage"}),
        f"letterlijke kopie, {_R7C}",
    ),
    "recipes/services/structuur_oude_weg.py": (frozenset({"final_weight"}), _R7C),
    "recipes/services/calc/vaste_gewichten.py": (
        frozenset({"amount_grams", "percentage"}),
        f"bijrekenaar van structuur_oude_weg, {_R7C}",
    ),
    "recipes/services/variantgewicht.py": (
        frozenset({"final_weight"}),
        f"leg_variantgewicht_vast via structuur_oude_weg, {_R7C}",
    ),
    "recipes/services/recipe_update.py": (
        frozenset({"final_weight", "batch_g", "percentage"}),
        f"_productie_oude_weg, {_R7C}; percentage op een ComponentInput: {_INVOER}",
    ),
    "recipes/services/batch_yield.py": (
        frozenset({"final_weight"}),
        f"herleiding zonder batch_g of niet eenduidig (_stuk_oude_weg), {_R7C}",
    ),
    "recipes/services/calc/rekenwijze.py": (
        frozenset({"rekenwijze"}),
        f"leg_rekenwijze_vast na de rij-aanmaak en het letterlijke herstel, {_R7C}",
    ),
    "recipes/services/calc/batch_vullen.py": (
        frozenset({"batch_g"}),
        "bevroren hulp van datamigratie 0051 en `recept_rekenweg vul` (R3); weigert na R5",
    ),
    "recipes/services/recipe_components_normalize.py": (frozenset({"percentage"}), _INVOER),
    "recipes/services/variant_maken.py": (
        frozenset({"final_weight", "batch_g", "rekenwijze"}),
        "kop van een nieuwe variant; de inhoud gaat via pas_toe (R13a)",
    ),
    "recipes/management/commands/import_recipes.py": (
        frozenset({"final_weight", "batch_g"}),
        f"{_KOP}; een batch uit een export bij een deeg dat niet eenduidig is (tot R7c)",
    ),
    "recipes/management/commands/load_golden_recipes.py": (
        frozenset({"final_weight", "batch_g"}),
        _KOP,
    ),
    "core/services/_fictieve_demo_catalog.py": (
        frozenset({"final_weight", "weight_grams"}),
        f"{_KOP}; {_NIEUW_PRODUCT}",
    ),
    "core/management/commands/seed_demo_data.py": (
        frozenset({"final_weight", "weight_grams"}),
        f"{_KOP}; {_NIEUW_PRODUCT}",
    ),
    "core/management/commands/_copy_tenant_import.py": (
        frozenset({"rekenwijze"}),
        "bakkerijkopie: ontbrekende koppels letterlijk bij een bestaand recept (R11c); R7c",
    ),
    "core/management/commands/import_seed_data.py": (frozenset({"weight_grams"}), _NIEUW_PRODUCT),
    "onboarding/services.py": (frozenset({"weight_grams"}), _NIEUW_PRODUCT),
    "platform_admin/scraper.py": (
        frozenset({"weight_grams"}),
        f"{_NIEUW_PRODUCT}; verrijking van een gescrapet product vóór de onboarding",
    ),
    "scripts/preview_bereiding.py": (
        frozenset({"batch_g", "percentage", "weight_grams"}),
        "dev-script op een wegwerpdatabase, draait niet in de app",
    ),
}

OVERSLAAN = frozenset(
    {"node_modules", ".venv", "venv", "migrations", "tests", "tests-browser", ".git", "static"}
)


def _naam(functie: ast.expr) -> str:
    if isinstance(functie, ast.Attribute):
        return functie.attr
    if isinstance(functie, ast.Name):
        return functie.id
    return ""


def _veld(knoop: ast.AST) -> str | None:
    """De veldnaam als *knoop* een string uit ``VELDEN`` is."""
    if isinstance(knoop, ast.Constant) and isinstance(knoop.value, str) and knoop.value in VELDEN:
        return knoop.value
    return None


def _strings(knoop: ast.AST) -> set[str]:
    return {veld for s in ast.walk(knoop) if (veld := _veld(s)) is not None}


def _uit_aanroep(knoop: ast.Call) -> set[str]:
    naam = _naam(knoop.func)
    uit: set[str] = set()
    for kw in knoop.keywords:
        if kw.arg in VELDEN and (naam in SCHRIJVERS or naam in MODELLEN):
            uit.add(kw.arg)
        elif kw.arg == "update_fields" or (kw.arg == "defaults" and naam in SCHRIJVERS):
            uit |= _strings(kw.value)
        elif kw.arg == "fields" and naam == "bulk_update":
            uit |= _strings(kw.value)
    if naam == "bulk_update":
        for arg in knoop.args[1:]:
            uit |= _strings(arg)
    if naam == "setattr" and len(knoop.args) > 1:
        if (veld := _veld(knoop.args[1])) is not None:
            uit.add(veld)
    return uit


def gezette_velden(bron: str) -> set[str]:
    """De velden uit ``VELDEN`` die *bron* zet."""
    uit: set[str] = set()
    for knoop in ast.walk(ast.parse(bron)):
        if isinstance(knoop, ast.Attribute) and isinstance(knoop.ctx, ast.Store):
            if knoop.attr in VELDEN:
                uit.add(knoop.attr)
        elif isinstance(knoop, ast.Call):
            uit |= _uit_aanroep(knoop)
    return uit


def _toegestaan(pad: str) -> frozenset[str]:
    for voorvoegsel, velden in TOEGESTAAN.items():
        if pad == voorvoegsel or (voorvoegsel.endswith("/") and pad.startswith(voorvoegsel)):
            return velden
    return frozenset()


def treffers(basis: Path) -> dict[str, set[str]]:
    """Per bestand de velden die het zet buiten wat daar toegestaan is."""
    uit: dict[str, set[str]] = {}
    for map_, mappen, bestanden in os.walk(basis):
        mappen[:] = [m for m in mappen if m not in OVERSLAAN]
        for bestand in bestanden:
            if not bestand.endswith(".py") or bestand.startswith(("test_", "tests_")):
                continue
            if bestand in ("tests.py", "conftest.py"):
                continue
            pad = Path(map_) / bestand
            tekst = pad.relative_to(basis).as_posix()
            velden = gezette_velden(pad.read_text(encoding="utf-8")) - _toegestaan(tekst)
            if velden:
                uit[tekst] = velden
    return uit


class SlotOpslagregelTests(SimpleTestCase):
    gevonden: dict[str, set[str]]

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.gevonden = treffers(Path(settings.BASE_DIR))

    def test_niemand_buiten_pas_toe_zet_een_receptgetal(self) -> None:
        nieuw = {}
        for pad, velden in self.gevonden.items():
            buiten = velden - UITZONDERINGEN.get(pad, (frozenset(), ""))[0]
            if buiten:
                nieuw[pad] = sorted(buiten)
        self.assertEqual(
            nieuw, {}, "Zet dit via pas_toe of productgewicht (slot 2), of zet het op de lijst."
        )

    def test_de_uitzonderingslijst_krimpt_mee(self) -> None:
        # In de open versie ontbreken eigen scripts en private apps; die uitzonderingen tellen daar niet.
        uitzonderingen = {
            pad: waarde
            for pad, waarde in UITZONDERINGEN.items()
            if INTERNE_CHECKOUT or (Path(settings.BASE_DIR) / pad).exists()
        }
        overbodig = {
            pad: sorted(velden - self.gevonden.get(pad, set()))
            for pad, (velden, _reden) in uitzonderingen.items()
            if velden - self.gevonden.get(pad, set())
        }
        self.assertEqual(overbodig, {}, "Haal deze uitzonderingen weg: ze zetten het niet meer.")

    def test_elke_uitzondering_heeft_een_reden(self) -> None:
        for pad, (_velden, reden) in UITZONDERINGEN.items():
            self.assertTrue(reden.strip(), pad)

    def test_een_nieuwe_schrijver_valt_op(self) -> None:
        with tempfile.TemporaryDirectory() as map_:
            basis = Path(map_)
            (basis / "winkel").mkdir()
            (basis / "winkel" / "nieuw.py").write_text("def f(ri):\n    ri.amount_grams = 1\n")
            (basis / "winkel" / "kort.py").write_text(
                "def g(qs, p):\n"
                "    qs.update(batch_g=2)\n"
                "    p.save(update_fields=['stuks_per_batch'])\n"
                "    setattr(p, 'weight_grams', 3)\n"
            )
            (basis / "winkel" / "netjes.py").write_text(
                "# ri.amount_grams = 1 in commentaar telt niet\n"
                "def h(ri):\n    return ri.amount_grams + Regel(percentage=1).percentage\n"
            )
            (basis / "recipes" / "services" / "calc" / "pas_toe").mkdir(parents=True)
            (basis / "recipes" / "services" / "calc" / "pas_toe" / "mag.py").write_text(
                "def k(ri):\n    ri.percentage = 1\n"
            )
            self.assertEqual(
                treffers(basis),
                {
                    "winkel/nieuw.py": {"amount_grams"},
                    "winkel/kort.py": {"batch_g", "stuks_per_batch", "weight_grams"},
                },
            )

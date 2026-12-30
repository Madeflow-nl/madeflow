"""De regeltabel van het plan (8 dec 2026) als code: elke code heeft een tak met een test met de
code in de naam, of noemt de commit die hem afdekt (COMMIT_R6a)."""

from __future__ import annotations

import re
from importlib import import_module
from pathlib import Path

from django.test import SimpleTestCase

from recipes.services.calc.pas_toe.regeltabel import REGELTABEL

# De codes uit de regeltabel van docs/plans/PLAN_RECEPT_EEN_REKENBRON.md (8 dec 2026), plus O1.
PLAN = {
    *(f"G{n}" for n in range(1, 10)),
    "V-gram",
    "V-batch",
    "V-variant",
    "V-variant-zm",
    "V-variant-batch",
    "V-variant-op-variant",
    "V-sub",
    "V-kindregel",
    "V-meelregel",
    "V-rest0",
    "V-gevolg",
    "V-product",
    "Tolerantie",
    "Volg standaard",
    "Koppel aan bestaand deeg",
    "Meelvinkje",
    "Weekwater",  # plan oude invoer weg, O1: wat het scherm nog zelf deed, nu een wijziging
    "Volgorde",
    "Ingredient",  # O2a
    "Leeg vel",  # O4, besluit productowner 10 dec ("1a")
    "V-variant-basisdeeg",  # bakkersproef f87a5ff34 oranje, besluit productowner 10 dec ("2a")
    "Herstel",  # R6g: herstel van een snapshot ("zet deze vorm", review Fable H3)
}


def _testnaam(code: str) -> str:
    return "test_" + re.sub(r"[^A-Za-z0-9]+", "_", code)


class RegeltabelTests(SimpleTestCase):
    def test_codes_zijn_die_van_het_plan(self) -> None:
        self.assertEqual(set(REGELTABEL), PLAN)

    def test_elke_tak_heeft_een_test_met_de_code_in_de_naam(self) -> None:
        tests = "".join(p.read_text() for p in Path(__file__).parent.glob("test*pas_toe*.py"))
        zonder = sorted(
            code
            for code, regel in REGELTABEL.items()
            if regel.tak and f"def {_testnaam(code)}" not in tests
        )
        self.assertEqual(zonder, [])

    def test_elke_tak_bestaat(self) -> None:
        for code, regel in REGELTABEL.items():
            if regel.tak:
                module, functie = regel.tak.split(".")
                with self.subTest(code=code):
                    mod = import_module(f"recipes.services.calc.pas_toe.{module}")
                    self.assertTrue(callable(getattr(mod, functie, None)), regel.tak)

    def test_regel_zonder_tak_noemt_zijn_commit(self) -> None:
        for code, regel in REGELTABEL.items():
            self.assertTrue(regel.commit, code)

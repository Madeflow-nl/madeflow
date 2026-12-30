"""Oude standaardwaarden herkennen en vervangen door NEVO-online 2025/9.0.

De echte oude waarden staan niet in de code; de tests zetten een verzonnen waardenset met zijn
eigen vingerafdruk in de tabel en controleren daarmee het contract.
"""

from __future__ import annotations

from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import SimpleTestCase

from core.test_base import MadeFlowTestCase
from recipes.constants import IngredientCategory
from recipes.models import Ingredient
from recipes.nutrition_data import AANVULLINGEN, NEVO_CODES, NUTRITION_DATA, NUTRITION_FIELDS
from recipes.services import nevo_verversing
from recipes.services.nevo_verversing import OUDE_VINGERAFDRUKKEN, nevo_vervanging, vingerafdruk

OUD = {
    "energy_kj": Decimal("1400"),
    "fat": Decimal("1.0"),
    "saturated_fat": Decimal("0.10"),
    "carbohydrates": Decimal("70.0"),
    "sugars": Decimal("0.5"),
    "protein": Decimal("10.0"),
    "salt": Decimal("0.01"),
}


def _tabel(*namen: str) -> dict[str, tuple[str, ...]]:
    return {vingerafdruk(OUD) or "": namen}


class NevoVervangingTests(SimpleTestCase):
    def test_oude_standaard_krijgt_nevo_waarden(self) -> None:
        with patch.dict(nevo_verversing.OUDE_VINGERAFDRUKKEN, _tabel("Tarwebloem"), clear=True):
            self.assertEqual(nevo_vervanging("Tarwebloem", OUD), NUTRITION_DATA["Tarwebloem"])

    def test_vingerafdruk_negeert_schrijfwijze_van_het_getal(self) -> None:
        anders = {**OUD, "energy_kj": Decimal("1400.000"), "saturated_fat": Decimal("0.1")}
        self.assertEqual(vingerafdruk(anders), vingerafdruk(OUD))

    def test_eigen_invoer_blijft_staan(self) -> None:
        eigen = {**OUD, "protein": Decimal("11.0")}
        with patch.dict(nevo_verversing.OUDE_VINGERAFDRUKKEN, _tabel("Tarwebloem"), clear=True):
            self.assertIsNone(nevo_vervanging("Tarwebloem", eigen))

    def test_ontbrekend_veld_geeft_niets(self) -> None:
        self.assertIsNone(vingerafdruk({**OUD, "salt": None}))
        self.assertIsNone(nevo_vervanging("Tarwebloem", {**OUD, "salt": None}))

    def test_dubbelzinnig_beslist_de_naam(self) -> None:
        tabel = _tabel("Speltmeel", "Speltbloem")
        with patch.dict(nevo_verversing.OUDE_VINGERAFDRUKKEN, tabel, clear=True):
            self.assertEqual(nevo_vervanging("spelt bloem", OUD), NUTRITION_DATA["Speltbloem"])
            self.assertIsNone(nevo_vervanging("Spelt", OUD))

    def test_al_gelijk_geeft_niets(self) -> None:
        nieuw = NUTRITION_DATA["Tarwebloem"]
        tabel = {vingerafdruk(nieuw) or "": ("Tarwebloem",)}
        with patch.dict(nevo_verversing.OUDE_VINGERAFDRUKKEN, tabel, clear=True):
            self.assertIsNone(nevo_vervanging("Tarwebloem", nieuw))

    def test_tabel_dekt_alleen_bestaande_namen_en_elke_naam_heeft_een_bron(self) -> None:
        namen = {naam for groep in OUDE_VINGERAFDRUKKEN.values() for naam in groep}
        self.assertLessEqual(namen, set(NUTRITION_DATA))
        for naam in NUTRITION_DATA:
            self.assertTrue((naam in NEVO_CODES) != (naam in AANVULLINGEN), naam)


class FillNutritionVerversTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.create(
            tenant=self.tenant, name="Tarwebloem test", category=IngredientCategory.BLOEM, **OUD
        )
        tabel = {vingerafdruk(OUD) or "": ("Tarwebloem",)}
        patcher = patch.dict(nevo_verversing.OUDE_VINGERAFDRUKKEN, tabel, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _run(self, **opts: object) -> str:
        out = StringIO()
        call_command("fill_nutrition", tenant=self.tenant.slug, stdout=out, **opts)
        return out.getvalue()

    def _waarden(self) -> dict[str, Decimal | None]:
        self.bloem.refresh_from_db()
        return {veld: getattr(self.bloem, veld) for veld in NUTRITION_FIELDS}

    def test_ververst_alleen_met_de_optie(self) -> None:
        self._run()
        self.assertEqual(self._waarden(), OUD)

        output = self._run(ververs_nevo=True)
        self.assertEqual(self._waarden(), NUTRITION_DATA["Tarwebloem"])
        self.assertIn("VERVERST NAAR NEVO 2025 Tarwebloem test", output)

    def test_dry_run_ververst_niets(self) -> None:
        output = self._run(ververs_nevo=True, dry_run=True)
        self.assertEqual(self._waarden(), OUD)
        self.assertIn("1 ververst naar NEVO 2025", output)

"""COMMIT_R16c: schrijvers zonder scherm zetten de batch, niet het stuksgewicht.

Een oud stuksgewicht (aanmaken met ``final_weight``, een oud exportbestand) wordt één keer de
batch via ``batch_uit_stuk``; ``pas_toe`` krijgt ``ZetBatch``, geen ``ZetStuk``. Verzonnen recepten.
"""

from __future__ import annotations

import json
import tempfile
from decimal import Decimal
from io import StringIO
from pathlib import Path
from typing import Any
from unittest import mock

from django.core.management import call_command

from core.test_base import MadeFlowTestCase
from recipes.models import Recipe
from recipes.services.calc import pas_toe as pas_toe_module
from recipes.services.calc.bereken import Standaardbatch, bereken
from recipes.services.calc.pas_toe import vorm as vorm_module
from recipes.services.calc.pas_toe.batch import batch_uit_stuk
from recipes.services.calc.pas_toe.vorm import ZetBatch
from recipes.services.recipe_create import IngredientInput, create_recipe
from recipes.services.recipe_duplicate import duplicate_recipe
from recipes.services.variant_maken import maak_variant

D0 = Decimal("0")


def _regel(naam: str, gram: str, *, meel: bool = False, nr: int = 0) -> IngredientInput:
    return IngredientInput(
        ingredient_name=naam,
        amount_grams=Decimal(gram),
        percentage=None,
        is_flour=meel,
        input_mode="gram",
        display_order=nr,
    )


def _deeg() -> list[IngredientInput]:
    return [_regel("BS-bloem", "1000", meel=True), _regel("BS-water", "650", nr=1)]


def _grammen(recept: Recipe) -> dict[str, Decimal]:
    uitkomst = bereken(recept, Standaardbatch())
    return {i.ingredient_name: i.grams for c in uitkomst.components for i in c.ingredients}


class BatchUitStukTests(MadeFlowTestCase):
    def test_aantal_maal_stuk_maal_verlies_op_een_honderdste(self) -> None:
        # Verlies is een percentage van het deeg: aantal x stuk / ((1 - p) x (1 - b)).
        self.assertEqual(batch_uit_stuk(20, Decimal("60"), Decimal("15"), D0), Decimal("1411.76"))
        self.assertEqual(
            batch_uit_stuk(42, Decimal("142.86"), Decimal("10"), D0), Decimal("6666.80")
        )
        self.assertEqual(
            batch_uit_stuk(1, Decimal("500"), Decimal("10"), Decimal("5")), Decimal("584.80")
        )

    def _maak(self, naam: str, **extra: Any) -> Recipe:
        return create_recipe(tenant=self.tenant, name=naam, ingredients=_deeg(), **extra)

    def test_aanmaken_met_stuk_zet_de_batch_en_geen_stuk(self) -> None:
        gezien: list[type] = []
        echt = pas_toe_module.pas_toe

        def spion(vorm: Any, wijziging: Any) -> Any:
            gezien.append(type(wijziging))
            return echt(vorm, wijziging)

        with mock.patch.object(pas_toe_module, "pas_toe", side_effect=spion):
            recept = self._maak(
                "BS-stuk",
                default_quantity=4,
                final_weight=Decimal("500"),
                production_loss=Decimal("10"),
                bake_loss=D0,
            )
        self.assertIn(ZetBatch, gezien)
        # R16e: een stuksgewicht bestaat niet meer als wijziging.
        self.assertFalse(hasattr(vorm_module, "ZetStuk"))
        # 4 x 500 g / 0,90 = 2222,22 g; het stuk volgt en is het oude stuk.
        self.assertEqual(recept.batch_g, Decimal("2222.22"))
        self.assertEqual(recept.final_weight, Decimal("500.00"))
        grammen = _grammen(recept)
        # De verhouding van de getypte grammen blijft: 1650 g naar 2222,22 g.
        self.assertAlmostEqual(grammen["BS-bloem"], Decimal("1346.80"), delta=Decimal("0.01"))
        self.assertAlmostEqual(grammen["BS-water"], Decimal("875.42"), delta=Decimal("0.01"))

    def test_kopie_en_variant_krijgen_de_batch_van_de_bron(self) -> None:
        bron = self._maak(
            "BS-bron", default_quantity=4, final_weight=Decimal("500"), production_loss=D0,
            bake_loss=D0,
        )  # fmt: skip
        kopie = duplicate_recipe(bron, self.tenant)
        variant = maak_variant(bron, self.tenant)
        self.assertEqual(kopie.batch_g, bron.batch_g)
        self.assertEqual(variant.batch_g, bron.batch_g)
        self.assertEqual(_grammen(kopie), _grammen(bron))


class ImportOudExportbestandTests(MadeFlowTestCase):
    def _draai(self, *recepten: dict[str, Any]) -> str:
        data = {
            "categories": [],
            "ingredients": [{"name": "BS-bloem", "category": "bloem"}],
            "recipes": list(recepten),
        }
        with tempfile.TemporaryDirectory() as map_:
            pad = Path(map_) / "recepten.json"
            pad.write_text(json.dumps(data), encoding="utf-8")
            fout = StringIO()
            call_command(
                "import_recipes", "--tenant-id", str(self.tenant.pk), "--path", str(pad),
                stdout=StringIO(), stderr=fout,
            )  # fmt: skip
        return fout.getvalue()

    @staticmethod
    def _recept(naam: str, stuk: str) -> dict[str, Any]:
        return {
            "name": naam,
            "final_weight": stuk,
            "default_quantity": 1,
            "production_loss": "0",
            "bake_loss": "0",
            "ingredients": [
                {"ingredient_name": "BS-bloem", "amount_grams": "300", "input_mode": "gram",
                 "is_flour": True, "display_order": 0},
            ],
        }  # fmt: skip

    def test_oud_bestand_met_stuksgewicht_geeft_die_batch(self) -> None:
        self._draai(self._recept("BS-oud", "500"))
        recept = Recipe.objects.for_tenant(self.tenant).get(name="BS-oud")
        self.assertEqual(recept.batch_g, Decimal("500.00"))
        self.assertEqual(recept.final_weight, Decimal("500.00"))

    def test_stuksgewicht_nul_of_minder_zonder_batch_wordt_geweigerd(self) -> None:
        fout = self._draai(self._recept("BS-nul", "0"), self._recept("BS-min", "-5"))
        self.assertIn("BS-nul", fout)
        self.assertIn("BS-min", fout)
        self.assertFalse(
            Recipe.objects.for_tenant(self.tenant).filter(name__in=["BS-nul", "BS-min"]).exists()
        )

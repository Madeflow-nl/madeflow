"""Het commando ``import_recipes`` schrijft via de vorm (R11b, plan één rekenweg).

Verzonnen testrecepten (alleen hoeveelheden). Een procentregel bewaart alleen zijn percentage;
de doelbakkerij is de enige die gewist en gevuld wordt; een subrecept dat niet in de doelbakkerij
staat is een weigering waarbij niets gewist wordt.
"""

from __future__ import annotations

import json
import tempfile
from decimal import Decimal
from io import StringIO
from pathlib import Path
from typing import Any

from django.core.management import call_command
from django.core.management.base import CommandError

from core.test_base import TwoTenantTestCase
from recipes.models import Ingredient, Recipe

_PCT_DEEG = {
    "name": "Proefdeeg",
    "final_weight": "500",
    "ingredients": [
        {"ingredient_name": "Proefbloem", "percentage": "100", "amount_grams": "300",
         "input_mode": "pct", "is_flour": True, "display_order": 0},
        {"ingredient_name": "Proefwater", "percentage": "65", "amount_grams": "195",
         "input_mode": "pct", "display_order": 1},
    ],
}  # fmt: skip


def _data(*recepten: dict[str, Any]) -> dict[str, Any]:
    return {
        "categories": [],
        "ingredients": [
            {"name": "Proefbloem", "category": "bloem"},
            {"name": "Proefwater", "category": "overig"},
        ],
        "recipes": list(recepten),
    }


class ImportRecipesCommandTests(TwoTenantTestCase):
    def _draai(self, data: dict[str, Any], *extra: str, tenant: Any = None) -> str:
        with tempfile.TemporaryDirectory() as map_:
            pad = Path(map_) / "recepten.json"
            pad.write_text(json.dumps(data), encoding="utf-8")
            uit = StringIO()
            call_command(
                "import_recipes",
                "--tenant-id",
                str((tenant or self.tenant).pk),
                "--path",
                str(pad),
                *extra,
                stdout=uit,
                stderr=StringIO(),
            )
        return uit.getvalue()

    def test_procentregels_zonder_gram(self) -> None:
        self._draai(_data(_PCT_DEEG))
        deeg = Recipe.objects.for_tenant(self.tenant).get(name="Proefdeeg")
        regels = {
            r.ingredient.name: r for r in deeg.recipe_ingredients.select_related("ingredient")
        }
        self.assertEqual(regels["Proefwater"].percentage, Decimal("65"))
        self.assertIsNone(regels["Proefwater"].amount_grams)
        self.assertIsNone(regels["Proefbloem"].amount_grams)
        self.assertEqual(deeg.rekenwijze, "pct")
        self.assertIsNotNone(deeg.batch_g)

    def test_subrecept_na_de_ouder_in_de_json(self) -> None:
        brood = {
            "name": "Proefbrood",
            "ingredients": [
                {"ingredient_name": "Proefbloem", "percentage": "100", "input_mode": "pct",
                 "is_flour": True, "display_order": 0},
            ],
            "components": [{"child_recipe_name": "Proefdeeg", "percentage": "50"}],
        }  # fmt: skip
        uit = self._draai(_data(brood, _PCT_DEEG))
        self.assertIn("1 composities", uit)
        ouder = Recipe.objects.for_tenant(self.tenant).get(name="Proefbrood")
        koppel = ouder.components.get()
        self.assertEqual(koppel.child_recipe.name, "Proefdeeg")
        self.assertEqual(koppel.percentage, Decimal("50"))
        self.assertIsNone(koppel.amount_grams)

    def test_clear_wist_alleen_de_doelbakkerij(self) -> None:
        self._draai(_data(_PCT_DEEG), tenant=self.other_tenant)
        Recipe.objects.create(tenant=self.tenant, name="Oud recept")
        self._draai(_data(_PCT_DEEG), "--clear")
        self.assertFalse(Recipe.objects.for_tenant(self.tenant).filter(name="Oud recept").exists())
        self.assertTrue(Recipe.objects.for_tenant(self.tenant).filter(name="Proefdeeg").exists())
        # De andere bakkerij houdt haar recept en ingrediënten.
        self.assertTrue(
            Recipe.objects.for_tenant(self.other_tenant).filter(name="Proefdeeg").exists()
        )
        self.assertTrue(
            Ingredient.objects.filter(tenant=self.other_tenant, name="Proefbloem").exists()
        )

    def test_subrecept_van_andere_bakkerij_geweigerd_niets_gewist(self) -> None:
        # Het subrecept bestaat alleen bij de andere bakkerij: de doelbakkerij kent het niet.
        Recipe.objects.create(tenant=self.other_tenant, name="Vreemd deeg")
        Recipe.objects.create(tenant=self.tenant, name="Oud recept")
        brood = {
            "name": "Proefbrood",
            "ingredients": [],
            "components": [{"child_recipe_name": "Vreemd deeg", "percentage": "50"}],
        }
        with self.assertRaises(CommandError):
            self._draai(_data(brood), "--clear")
        # Transactie teruggedraaid: niets gewist, niets aangemaakt.
        self.assertTrue(Recipe.objects.for_tenant(self.tenant).filter(name="Oud recept").exists())
        self.assertFalse(Recipe.objects.for_tenant(self.tenant).filter(name="Proefbrood").exists())

    def test_allergenen_zijn_een_voorstel_en_noten_komt_erbij(self) -> None:
        """Koude blik 9453906d4 (buiten de diff): ``import_recipes`` maakte ingrediënten als
        bevestigd aan en sloeg de controle op zekere allergenen over. Nu een voorstel."""
        data = _data(_PCT_DEEG)
        data["ingredients"].append(
            {"name": "Notenmix", "category": "overig", "allergens": ["peanuts"]}
        )
        data["ingredients"].append(
            {"name": "Proefzout", "category": "overig", "allergen_free": True}
        )
        self._draai(data)
        noten = Ingredient.objects.get(tenant=self.tenant, name="Notenmix")
        self.assertTrue(noten.allergenen_onbevestigd)
        self.assertEqual(noten.allergens[0], "peanuts")
        self.assertIn("nuts", noten.allergens)
        zout = Ingredient.objects.get(tenant=self.tenant, name="Proefzout")
        self.assertTrue(zout.allergen_free)
        self.assertTrue(zout.allergenen_onbevestigd)


def _importeer(tenant: Any, data: dict[str, Any]) -> None:
    with tempfile.TemporaryDirectory() as map_:
        pad = Path(map_) / "recepten.json"
        pad.write_text(json.dumps(data), encoding="utf-8")
        call_command(
            "import_recipes", "--tenant-id", str(tenant.pk), "--path", str(pad),
            stdout=StringIO(), stderr=StringIO(),
        )  # fmt: skip


class ExportBatchHeenEnTerugTests(TwoTenantTestCase):
    """R16g: de export schrijft de batch en het aantal, niet het stuksgewicht; de import leest
    beide (een oud bestand met ``final_weight`` blijft werken)."""

    def _export(self) -> dict[str, Any]:
        with tempfile.TemporaryDirectory() as map_:
            pad = Path(map_) / "recepten.json"
            call_command(
                "export_recipes",
                "--tenant-id",
                str(self.tenant.pk),
                "--output",
                str(pad),
                stdout=StringIO(),
            )
            data: dict[str, Any] = json.loads(pad.read_text())
        return data

    def test_export_schrijft_batch_en_aantal_en_de_import_zet_ze_terug(self) -> None:
        _importeer(self.tenant, _data(_PCT_DEEG))
        bron = Recipe.objects.for_tenant(self.tenant).get(name="Proefdeeg")
        Recipe.objects.filter(pk=bron.pk).update(batch_g=Decimal("6000"), default_quantity=12)

        data = self._export()
        rij = next(r for r in data["recipes"] if r["name"] == "Proefdeeg")
        self.assertNotIn("final_weight", rij)
        self.assertEqual((Decimal(rij["batch_g"]), rij["default_quantity"]), (Decimal("6000"), 12))

        _importeer(self.other_tenant, data)
        kopie = Recipe.objects.for_tenant(self.other_tenant).get(name="Proefdeeg")
        self.assertEqual((kopie.batch_g, kopie.default_quantity), (Decimal("6000.00"), 12))
        self.assertEqual(kopie.recipe_ingredients.get(ingredient__name="Proefwater").percentage,
                         Decimal("65"))  # fmt: skip

    def test_export_bevat_geen_recepten_van_een_andere_bakkerij(self) -> None:
        Recipe.objects.create(tenant=self.other_tenant, name="Vreemd brood")
        self.assertNotIn("Vreemd brood", {r["name"] for r in self._export()["recipes"]})

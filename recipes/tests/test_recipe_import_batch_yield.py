"""Opbrengst-veld door de importer-keten (batch-opbrengst COMMIT_6).

Parse: de yield-sleutels landen op ParsedRecipe (fail-safe None bij onzin of
oude parse-vorm). Confirm: alleen een door de review-stap bevestigde opbrengst
(``batch_yield_confirmed``, COMMIT_7-contract) zet batch-modus aan; zonder die
sleutel is het gedrag byte-identiek aan voorheen.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.urls import reverse

from core.test_base import MadeFlowTestCase
from recipes.models import Recipe
from recipes.models_import import RecipeImport
from recipes.services.recipe_import.confirm import confirm_import
from recipes.services.recipe_import.parse import _build_recipe
from recipes.services.recipe_import.review import ReviewEditError, apply_edit


def _raw_ing(name: str, *, grams: float | None = None, pct: float | None = None) -> dict[str, Any]:
    return {
        "ingredient_name": name,
        "percentage": pct,
        "amount_grams": grams,
        "unit": "g" if grams is not None else None,
        "is_flour": True,
        "role": "flour",
        "source_text": f"{name} {grams or pct}",
        "confidence": "hoog",
    }


def _raw_recipe(name: str, ingredients: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
    node: dict[str, Any] = {
        "name": name,
        "total_pct": None,
        "confidence": "hoog",
        "source_cells": None,
        "ingredients": ingredients,
        "components": [],
        "preparation_steps": [],
        "sanity": None,
        "role": None,
    }
    node.update(extra)
    return node


class ParseYieldVeldenTests(MadeFlowTestCase):
    """De yield-sleutels uit de model-respons landen gevalideerd op ParsedRecipe."""

    def test_yield_velden_worden_overgenomen_en_omgerekend(self) -> None:
        raw = _raw_recipe(
            "Boterkoek",
            [_raw_ing("Bloem", grams=4389)],
            yield_count=42,
            yield_amount=10,
            yield_unit="kg",
            yield_source_text="opbrengst: 10 kg deeg, 42 stuks per plaat",
        )
        parsed = _build_recipe(raw)
        self.assertEqual(parsed.yield_count, 42.0)
        self.assertEqual(parsed.yield_grams, 10000.0)
        self.assertEqual(parsed.yield_source_text, "opbrengst: 10 kg deeg, 42 stuks per plaat")

    def test_oude_parse_vorm_zonder_yield_sleutels_blijft_laden(self) -> None:
        parsed = _build_recipe(_raw_recipe("Vloerbrood", [_raw_ing("Bloem", pct=100)]))
        self.assertIsNone(parsed.yield_count)
        self.assertIsNone(parsed.yield_grams)
        self.assertIsNone(parsed.yield_source_text)

    def test_onzin_opbrengst_wordt_fail_safe_none(self) -> None:
        """Misbruikscenario: 0, negatief of niet-numeriek wordt None, nooit blind door."""
        raw = _raw_recipe(
            "Onzin",
            [_raw_ing("Bloem", grams=1000)],
            yield_count=0,
            yield_amount=-5,
            yield_unit="kg",
            yield_source_text="",
        )
        parsed = _build_recipe(raw)
        self.assertIsNone(parsed.yield_count)
        self.assertIsNone(parsed.yield_grams)
        self.assertIsNone(parsed.yield_source_text)

    def test_bool_als_opbrengst_wordt_none(self) -> None:
        parsed = _build_recipe(
            _raw_recipe("Bool", [_raw_ing("Bloem", grams=1000)], yield_count=True)
        )
        self.assertIsNone(parsed.yield_count)


class ConfirmBatchYieldTests(MadeFlowTestCase):
    """Alleen een bevestigde opbrengst zet batch-modus aan bij confirm."""

    def setUp(self) -> None:
        super().setUp()
        # Deterministische golden: geen tenant-verliezen in de cascade.
        self.tenant.default_production_loss = Decimal("0")
        self.tenant.default_bake_loss = Decimal("0")
        self.tenant.save(update_fields=["default_production_loss", "default_bake_loss"])

    def _import(self, raw: dict[str, Any]) -> RecipeImport:
        return RecipeImport.objects.create(
            tenant=self.tenant,
            source_filename="batch.xlsx",
            source_file="tenants/x/recipe_imports/batch.xlsx",
            kind="excel",
            status="review",
            raw_parse=raw,
        )

    def test_bevestigde_opbrengst_zet_batch_aan_met_afgeleid_stuksgewicht(self) -> None:
        imp = self._import(
            {
                "recipes": [
                    _raw_recipe(
                        "Boterkoek",
                        [_raw_ing("Bloem", grams=4389)],
                        batch_yield_confirmed=42,
                    )
                ],
                "components": [],
            }
        )
        result = confirm_import(imp)
        self.assertEqual(result.created, ["Boterkoek"])
        recept = Recipe.objects.for_tenant(self.tenant).get(name="Boterkoek")
        self.assertTrue(recept.batch_invoer)
        self.assertEqual(recept.default_quantity, 42)
        # 4389 / 1,0 (geen verliezen) / 42 = 104,50
        self.assertEqual(recept.final_weight, Decimal("104.50"))

    def test_zonder_bevestiging_exact_huidig_gedrag(self) -> None:
        """Geparste yield-velden alleen = prefill; nooit stil batch aanzetten."""
        imp = self._import(
            {
                "recipes": [
                    _raw_recipe(
                        "Vloerbrood",
                        [_raw_ing("Bloem", grams=1000)],
                        yield_count=42,
                        yield_grams=10000,
                    )
                ],
                "components": [],
            }
        )
        result = confirm_import(imp)
        self.assertEqual(result.created, ["Vloerbrood"])
        recept = Recipe.objects.for_tenant(self.tenant).get(name="Vloerbrood")
        self.assertFalse(recept.batch_invoer)
        self.assertEqual(recept.default_quantity, 1)
        self.assertIsNone(recept.final_weight)

    def test_pct_only_bron_met_bevestiging_blokkeert_zonder_half_recept(self) -> None:
        """Savepoint-gedrag: mislukte afleiding rolt de create terug, node geblokkeerd."""
        imp = self._import(
            {
                "recipes": [
                    _raw_recipe(
                        "Pct-deeg",
                        [_raw_ing("Bloem", pct=100)],
                        batch_yield_confirmed=10,
                    )
                ],
                "components": [],
            }
        )
        result = confirm_import(imp)
        self.assertEqual(result.created, [])
        self.assertEqual(len(result.blocked), 1)
        self.assertEqual(result.blocked[0]["name"], "Pct-deeg")
        self.assertFalse(Recipe.objects.for_tenant(self.tenant).filter(name="Pct-deeg").exists())

    def test_ongeldige_bevestigde_opbrengst_blokkeert(self) -> None:
        """Service-vangnet: 0 of niet-int in batch_yield_confirmed = blokkeren."""
        imp = self._import(
            {
                "recipes": [
                    _raw_recipe(
                        "Nul-opbrengst",
                        [_raw_ing("Bloem", grams=1000)],
                        batch_yield_confirmed=0,
                    )
                ],
                "components": [],
            }
        )
        result = confirm_import(imp)
        self.assertEqual(result.created, [])
        self.assertEqual(len(result.blocked), 1)
        self.assertFalse(
            Recipe.objects.for_tenant(self.tenant).filter(name="Nul-opbrengst").exists()
        )


class SetOpbrengstReviewEditTests(MadeFlowTestCase):
    """De review-actie set_opbrengst (COMMIT_7): zetten, aanpassen, leegmaken."""

    def setUp(self) -> None:
        super().setUp()
        self.imp = RecipeImport.objects.create(
            tenant=self.tenant,
            source_filename="batch.xlsx",
            source_file="tenants/x/recipe_imports/batch.xlsx",
            kind="excel",
            status="review",
            raw_parse={
                "recipes": [
                    _raw_recipe("Boterkoek", [_raw_ing("Bloem", grams=4389)], yield_count=42)
                ],
                "components": [],
            },
        )

    def _node(self) -> dict[str, Any]:
        self.imp.refresh_from_db()
        node: dict[str, Any] = self.imp.raw_parse["recipes"][0]
        return node

    def test_zetten_schrijft_batch_yield_confirmed(self) -> None:
        apply_edit(self.imp, {"action": "set_opbrengst", "recipe_index": 0, "batch_yield": 42})
        self.assertEqual(self._node()["batch_yield_confirmed"], 42)
        # Bakkers-bevestiging, geen parse-correctie: de correctie-teller blijft staan.
        self.assertEqual(self.imp.correction_count or 0, 0)

    def test_aanpassen_overschrijft(self) -> None:
        apply_edit(self.imp, {"action": "set_opbrengst", "recipe_index": 0, "batch_yield": 42})
        apply_edit(self.imp, {"action": "set_opbrengst", "recipe_index": 0, "batch_yield": 30})
        self.assertEqual(self._node()["batch_yield_confirmed"], 30)

    def test_leegmaken_schrijft_expliciete_opt_out(self) -> None:
        """Leeg veld = expliciete None (sleutel blijft): de UI vult de prefill niet
        terug en 'laat staan bij bevestigen' zet 'm niet alsnog door."""
        apply_edit(self.imp, {"action": "set_opbrengst", "recipe_index": 0, "batch_yield": 42})
        apply_edit(self.imp, {"action": "set_opbrengst", "recipe_index": 0, "batch_yield": None})
        node = self._node()
        self.assertIn("batch_yield_confirmed", node)
        self.assertIsNone(node["batch_yield_confirmed"])

    def test_leegmaken_daarna_confirm_landt_zonder_batch(self) -> None:
        """De expliciete opt-out leest confirm als 'geen batch' (huidig gedrag)."""
        apply_edit(self.imp, {"action": "set_opbrengst", "recipe_index": 0, "batch_yield": None})
        self.imp.refresh_from_db()
        result = confirm_import(self.imp)
        self.assertEqual(result.created, ["Boterkoek"])
        recept = Recipe.objects.for_tenant(self.tenant).get(name="Boterkoek")
        self.assertFalse(recept.batch_invoer)
        self.assertIsNone(recept.final_weight)

    def test_onbekende_recipe_index_geweigerd(self) -> None:
        with self.assertRaises(ReviewEditError):
            apply_edit(self.imp, {"action": "set_opbrengst", "recipe_index": 9, "batch_yield": 42})
        self.assertNotIn("batch_yield_confirmed", self._node())

    def test_end_to_end_bevestigde_opbrengst_landt_als_batch_recept(self) -> None:
        """Review-actie -> confirm: het recept landt met batch_invoer + afgeleid stuksgewicht."""
        self.tenant.default_production_loss = Decimal("0")
        self.tenant.default_bake_loss = Decimal("0")
        self.tenant.save(update_fields=["default_production_loss", "default_bake_loss"])
        apply_edit(self.imp, {"action": "set_opbrengst", "recipe_index": 0, "batch_yield": 42})
        self.imp.refresh_from_db()
        result = confirm_import(self.imp)
        self.assertEqual(result.created, ["Boterkoek"])
        recept = Recipe.objects.for_tenant(self.tenant).get(name="Boterkoek")
        self.assertTrue(recept.batch_invoer)
        self.assertEqual(recept.default_quantity, 42)
        self.assertEqual(recept.final_weight, Decimal("104.50"))

    def test_edit_endpoint_geweigerd_voor_niet_superuser(self) -> None:
        """Misbruikscenario: de import-tool is superuser-only (bestaand gate-patroon)."""
        self.client.force_login(self.user)  # tenant-staff, geen superuser
        resp = self.client.patch(
            reverse("recipes:recipe_import_edit", args=[self.imp.pk]),
            data='{"action": "set_opbrengst", "recipe_index": 0, "batch_yield": 42}',
            content_type="application/json",
        )
        self.assertIn(resp.status_code, (302, 403))
        self.assertNotIn("batch_yield_confirmed", self._node())

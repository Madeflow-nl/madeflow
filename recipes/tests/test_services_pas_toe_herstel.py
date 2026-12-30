"""Herstel van een snapshot als "zet deze vorm" (COMMIT_R6g, ADR-0028, review Fable H3, K21 deel 1).

Verzonnen recepten en snapshots.
"""

from __future__ import annotations

import copy
from dataclasses import replace
from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction

from core.models import ActivityLog
from recipes.constants import Rekenwijze
from recipes.models import Recipe, RecipeComposition, RecipeIngredient
from recipes.services.batch_yield import stuksgewicht_uit
from recipes.services.calc.batch_vullen import batch_van_het_scherm
from recipes.services.calc.bereken import Standaardbatch, bereken
from recipes.services.calc.pas_toe import pas_toe
from recipes.services.calc.pas_toe.lezen import vorm_van
from recipes.services.calc.pas_toe.vorm import Geweigerd, ZetVorm
from recipes.services.calc.verlies import verliesfactor
from recipes.services.recept_versie import (
    bouw_snapshot,
    herstel_snapshot,
    kern,
    vergelijk_snapshots,
    zelfde_stand,
)
from recipes.services.recipe_calc import resolve_recipe_loss
from recipes.tests.test_services_recept_versie import VersieBasis


def _oud(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Een snapshot zoals vóór de ombouw: gram én % per regel, geen rekenwijze, geen batch, wel
    het stuksgewicht van het recept (tot R16g)."""
    oud = copy.deepcopy(snapshot)
    oud["recept"]["final_weight"] = "650.00"
    oud["recept"].pop("batch_g")
    oud["recept"].pop("rekenwijze")
    for k in oud["koppelingen"]:
        k.pop("rekenwijze")
    oud["regels"][0]["amount_grams"] = "3800.00"
    oud["regels"][1]["amount_grams"] = "2660.00"
    return oud


def _som(recept: Recipe) -> Decimal:
    uitkomst = bereken(recept, Standaardbatch())
    return sum((i.grams for c in uitkomst.components for i in c.ingredients), Decimal(0))


class HerstelZetVormTests(VersieBasis):
    def test_Herstel_de_vorm_van_de_versie_wordt_de_vorm_van_het_recept(self) -> None:
        vorm = vorm_van(self.brood)
        nieuw = replace(vorm, aantal=12)
        self.assertEqual(pas_toe(vorm, ZetVorm(nieuw)), nieuw)
        # Ook in een deeg zonder rekenwijze: herstel past geen regel toe (geen G1-weigering).
        leeg = replace(vorm, rekenwijze=Rekenwijze.ONBEPAALD)
        self.assertEqual(pas_toe(leeg, ZetVorm(nieuw)), nieuw)

    def test_Herstel_weigert_een_vorm_van_een_ander_recept(self) -> None:
        vorm = vorm_van(self.brood)
        ander = replace(vorm, recept_id=self.desem.pk)
        uitkomst = pas_toe(vorm, ZetVorm(ander))
        assert isinstance(uitkomst, Geweigerd)
        self.assertEqual(uitkomst.code, "Herstel")

    def test_K21_oude_snapshot_houdt_per_regel_een_getal(self) -> None:
        oud = _oud(bouw_snapshot(self.brood))
        self.waterregel.percentage = Decimal("80")
        self.waterregel.save()
        Recipe.objects.filter(pk=self.brood.pk).update(rekenwijze="", batch_g=Decimal("1"))

        herstel_snapshot(self.brood, oud)

        self.brood.refresh_from_db()
        self.assertEqual(self.brood.rekenwijze, Rekenwijze.PCT)  # bepaal op de snapshotrijen
        regels = list(self.brood.recipe_ingredients.order_by("display_order"))
        self.assertEqual([r.percentage for r in regels], [Decimal("100"), Decimal("70")])
        self.assertEqual([r.amount_grams for r in regels], [None, None])
        koppel = RecipeComposition.objects.get(parent_recipe=self.brood)
        self.assertEqual((koppel.rekenwijze, koppel.amount_grams), (Rekenwijze.PCT, None))
        # De batch zoals de migratie van R3 hem voor deze stand vult, en scherm = werkvel.
        self.assertEqual(self.brood.batch_g, batch_van_het_scherm(self.brood))
        self.assertAlmostEqual(float(_som(self.brood)), float(self.brood.batch_g or 0), delta=0.05)
        # De oude snapshot en de nieuwe stand zijn dezelfde versie (de gram telt niet, P1).
        self.assertTrue(zelfde_stand(oud, bouw_snapshot(self.brood)))
        self.assertEqual(vergelijk_snapshots(oud, bouw_snapshot(self.brood)), [])

    def test_nieuwe_snapshot_terugzetten_en_vastleggen_is_dezelfde_stand(self) -> None:
        voor = bouw_snapshot(self.brood)
        self.waterregel.percentage = Decimal("80")
        self.waterregel.save()
        Recipe.objects.filter(pk=self.brood.pk).update(final_weight=Decimal("700"))
        RecipeComposition.objects.filter(parent_recipe=self.brood).delete()

        herstel_snapshot(self.brood, voor)

        na = bouw_snapshot(self.brood)
        self.assertTrue(zelfde_stand(voor, na))
        self.assertEqual(na["recept"]["batch_g"], voor["recept"]["batch_g"])
        # R16g: de nieuwe snapshot draagt geen stuk; het opgeslagen stuk volgt uit de batch.
        self.assertNotIn("final_weight", na["recept"])
        self.brood.refresh_from_db()
        factor = verliesfactor(*resolve_recipe_loss(self.brood))
        self.assertEqual(
            self.brood.final_weight,
            stuksgewicht_uit(Decimal(voor["recept"]["batch_g"]), factor, 10),
        )

    def test_oude_snapshot_zet_het_stuk_letterlijk_terug_K21(self) -> None:
        """De snapshotlezer voor oude snapshots: het stuksgewicht van toen gaat terug."""
        voor = bouw_snapshot(self.brood)
        oud = {**voor, "recept": {**voor["recept"], "final_weight": "640.00"}}

        herstel_snapshot(self.brood, oud, ook_ongewijzigd=True)

        self.brood.refresh_from_db()
        self.assertEqual(self.brood.final_weight, Decimal("640.00"))

    def test_G8_herstel_van_de_live_stand_schrijft_niets(self) -> None:
        voor = bouw_snapshot(self.brood)
        Recipe.objects.filter(pk=self.brood.pk).update(updated_at="2026-01-01T00:00:00Z")
        self.brood.refresh_from_db()
        gram = list(self.brood.recipe_ingredients.values_list("amount_grams", flat=True))

        herstel_snapshot(self.brood, voor)

        self.brood.refresh_from_db()
        self.assertEqual(self.brood.updated_at.year, 2026)
        self.assertEqual(self.brood.updated_at.month, 1)
        self.assertEqual(
            list(self.brood.recipe_ingredients.values_list("amount_grams", flat=True)), gram
        )
        self.assertTrue(ActivityLog.objects.filter(action="recipe_snapshot_restored").exists())

    def test_ook_ongewijzigd_zet_de_vorm_wel(self) -> None:
        voor = bouw_snapshot(self.brood)
        herstel_snapshot(self.brood, voor, ook_ongewijzigd=True)
        self.assertFalse(self.brood.recipe_ingredients.filter(amount_grams__isnull=False).exists())
        self.assertTrue(zelfde_stand(voor, bouw_snapshot(self.brood)))

    def test_kern_negeert_een_gram_op_een_procentregel(self) -> None:
        voor = bouw_snapshot(self.brood)
        zonder = copy.deepcopy(voor)
        for r in zonder["regels"]:
            r["amount_grams"] = None
        self.assertEqual(kern(voor), kern(zonder))
        self.assertTrue(zelfde_stand(voor, zonder))
        anders = copy.deepcopy(zonder)
        anders["regels"][1]["percentage"] = "72.00"
        self.assertFalse(zelfde_stand(voor, anders))

    def test_kern_met_en_zonder_batch_en_rekenwijze(self) -> None:
        from recipes.services.calc.rekenwijze import leg_rekenwijze_vast

        leg_rekenwijze_vast(self.brood)
        voor = bouw_snapshot(self.brood)
        self.assertEqual(voor["recept"]["rekenwijze"], Rekenwijze.PCT)
        oud = copy.deepcopy(voor)
        oud["recept"].pop("batch_g")
        oud["recept"].pop("rekenwijze")
        for k in oud["koppelingen"]:
            k.pop("rekenwijze")
        self.assertTrue(zelfde_stand(oud, voor))
        ander = copy.deepcopy(voor)
        ander["recept"]["rekenwijze"] = Rekenwijze.GRAM
        self.assertFalse(zelfde_stand(ander, voor))

    def test_productgetallen_alleen_als_de_snapshot_ze_kent(self) -> None:
        voor = bouw_snapshot(self.brood)
        self.assertIn("producten", voor)
        oud = copy.deepcopy(voor)
        oud.pop("producten")
        self.waterregel.percentage = Decimal("80")
        self.waterregel.save()
        herstel_snapshot(self.brood, oud)
        self.assertFalse(ActivityLog.objects.filter(action="product_uit_receptversie").exists())

    def test_kopie_van_een_subrecept_krijgt_ook_een_getal_per_regel(self) -> None:
        """``herstel_met_kinderen`` (``eigen``) zet de kindproef op een kopie via dezelfde weg."""
        voor = bouw_snapshot(self.brood)
        kopie = Recipe.objects.create(tenant=self.tenant, name="V-brood (kopie)")
        snapshot = copy.deepcopy(voor)
        snapshot["recept"]["name"] = kopie.name
        snapshot["koppelingen"] = []
        herstel_snapshot(kopie, snapshot)
        self.assertEqual(
            list(
                kopie.recipe_ingredients.order_by("display_order").values_list(
                    "percentage", "amount_grams"
                )
            ),
            [(Decimal("100"), None), (Decimal("70"), None)],
        )

    # Misbruikscenario's
    def test_onbekend_formaat_weigert(self) -> None:
        with self.assertRaises(ValueError):
            herstel_snapshot(self.brood, {"formaat": 2})

    def test_subrecept_van_een_andere_bakkerij_weigert_en_schrijft_niets(self) -> None:
        vreemd = Recipe.objects.create(tenant=self.other_tenant, name="V-vreemd")
        snapshot = bouw_snapshot(self.brood)
        snapshot["koppelingen"][0]["child_recipe_id"] = vreemd.pk
        snapshot["regels"][1]["percentage"] = "90.00"
        with self.assertRaises(ValidationError), transaction.atomic():
            herstel_snapshot(self.brood, snapshot)
        self.waterregel.refresh_from_db()
        self.assertEqual(self.waterregel.percentage, Decimal("70"))
        self.assertTrue(RecipeComposition.objects.filter(child_recipe=self.desem).exists())

    def test_ingredient_van_een_andere_bakkerij_weigert(self) -> None:
        from recipes.models import Ingredient

        vreemd = Ingredient.objects.create(tenant=self.other_tenant, name="V-vreemd")
        snapshot = bouw_snapshot(self.brood)
        snapshot["regels"][1]["ingredient_id"] = vreemd.pk
        with self.assertRaises(ValidationError), transaction.atomic():
            herstel_snapshot(self.brood, snapshot)
        self.assertFalse(RecipeIngredient.objects.filter(ingredient=vreemd).exists())

    def test_verdwenen_subrecept_weigert_met_melding(self) -> None:
        snapshot = bouw_snapshot(self.brood)
        RecipeComposition.objects.filter(parent_recipe=self.brood).delete()
        self.desem.delete()
        with self.assertRaisesMessage(ValidationError, "V-desem"), transaction.atomic():
            herstel_snapshot(self.brood, snapshot)

"""De bouwstenen van de opslag die het voorbeeld in het geheugen deelt (COMMIT_R14d).

``structuur_vorm`` is de structuuropslag zonder ``schrijf_vorm``; ``productie_vorm(vorm=)``
rekent verder op een vorm die nog niet in de tabellen staat; ``gevolgde_gewichten`` en
``productievelden`` zijn de regel en de controles van de productieopslag zonder te schrijven.
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError

from core.test_base import MadeFlowTestCase
from products.models import Product
from recipes.models import Ingredient, Recipe
from recipes.services.calc.pas_toe.invoer import ProductieIn
from recipes.services.calc.pas_toe.lezen import vorm_van
from recipes.services.calc.pas_toe.opslag import NietDroog, sla_structuur_op, structuur_vorm
from recipes.services.calc.pas_toe.productie import lees_vorm, productie_vorm
from recipes.services.calc.rekenwijze import leg_rekenwijze_vast
from recipes.services.productgewicht import afleidstand, gevolgde_gewichten
from recipes.services.recipe_create import IngredientInput
from recipes.services.recipe_update import productievelden, vorige_hoofddeegvlaggen
from recipes.tests.harnas.vormen import bouw_vormen
from recipes.tests.test_services_opslag_ongewijzigd import invoer

D = Decimal


class OpslagInHetGeheugenTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.recept = Recipe.objects.select_related("tenant").get(
            pk=bouw_vormen(self.tenant)["01_pct"].pk
        )
        leg_rekenwijze_vast(self.recept)
        self.recept.refresh_from_db()

    def _regels(self, **water: Any) -> list[IngredientInput]:
        regels, _ = invoer(self.recept)
        return [replace(r, **water) if r.ingredient_name == "Water" else r for r in regels]

    def test_structuur_vorm_is_wat_de_opslag_schrijft(self) -> None:
        regels = self._regels(percentage=D("71"))
        vlaggen = vorige_hoofddeegvlaggen(self.recept)

        droog, behoud = structuur_vorm(self.recept, self.tenant, regels, [], vlaggen, droog=True)
        sla_structuur_op(self.recept, self.tenant, regels, [], vlaggen)

        self.assertFalse(behoud)
        bewaard = vorm_van(Recipe.objects.get(pk=self.recept.pk))
        self.assertEqual(
            sorted((r.ingredient_id, r.getal) for r in droog.regels),
            sorted((r.ingredient_id, r.getal) for r in bewaard.regels),
        )

    def test_droog_maakt_geen_ingredient_aan(self) -> None:
        nieuw = replace(self._regels()[-1], ingredient_name="V-Maanzaad", display_order=99)

        with self.assertRaises(NietDroog):
            structuur_vorm(self.recept, self.tenant, [*self._regels(), nieuw], [], {}, droog=True)
        self.assertFalse(Ingredient.objects.filter(name="V-Maanzaad").exists())

    def test_productie_vorm_op_een_meegegeven_vorm(self) -> None:
        invoer_ = ProductieIn(batch=D("9000"))

        uit_tabellen = productie_vorm(self.recept, invoer_)
        meegegeven = productie_vorm(self.recept, invoer_, vorm=lees_vorm(self.recept))

        self.assertEqual(uit_tabellen, meegegeven)

    def test_gevolgde_gewichten_schrijft_niet(self) -> None:
        product = Product.objects.create(
            tenant=self.tenant, name="V-stuk", recipe=self.recept, weight_grams=None
        )
        recept = Recipe.objects.get(pk=self.recept.pk)
        recept.batch_invoer, recept.final_weight = True, D("500")
        vorig = afleidstand(self.recept)

        gevolgd = gevolgde_gewichten(recept, [product], vorig=vorig, getypt=product.pk)

        self.assertEqual([p.pk for p, _ in gevolgd], [product.pk])  # een leeg gewicht volgt
        product.refresh_from_db()
        self.assertIsNone(product.weight_grams)

    def test_gevolgde_gewichten_laat_een_ingevuld_gewicht_staan(self) -> None:
        """Besluit productowner 10 dec 2026: een ingevuld gewicht verandert niet stil (keuze)."""
        product = Product.objects.create(
            tenant=self.tenant, name="V-stuk", recipe=self.recept, weight_grams=80
        )
        recept = Recipe.objects.get(pk=self.recept.pk)
        recept.batch_invoer, recept.final_weight = True, D("500")
        vorig = afleidstand(self.recept)

        self.assertEqual(gevolgde_gewichten(recept, [product], vorig=vorig, getypt=product.pk), [])

    def test_productievelden_weigert_zoals_de_opslag(self) -> None:
        with self.assertRaises(ValidationError):
            productievelden(self.recept, {"default_quantity": None}, (False, False))
        with self.assertRaises(ValidationError):
            productievelden(self.recept, {"default_quantity": 0}, (False, False))
        self.assertEqual(
            productievelden(
                self.recept, {"default_quantity": 3, "bake_loss": None}, (False, False)
            ),
            {"default_quantity": 3},
        )

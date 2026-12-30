"""Werkvel van een recept per stuk: deeg als rest + vulling met een vast gewicht (Ruben, 10 dec 2026).

Cinnamonrolls bij De Zaaikamer: Croissantdeeg als basisdeeg (rest), Kaneelvulling als koppel
met 2429 g en geen percentage, 87 stuks van 125 g. Zo'n deeg is niet eenduidig; het werkvel
moet de vulling met het aantal laten meeschalen en het deeg niet laten verdwijnen.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from core.test_base import MadeFlowTestCase
from production.dataclasses import (
    CategoryData,
    DayQuantities,
    ProductData,
    ProductionContext,
    TotalData,
)
from production.services.preparation import compute_product_calculation_bundle
from products.models import Product
from recipes.constants import ComponentRole
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.services.omzetting_per_vorm import maak_eenduidig, plan_voor

D = Decimal


class WerkvelCinnamonrollsTests(MadeFlowTestCase):
    day = date(2026, 12, 15)

    def _ingr(self, naam: str) -> Ingredient:
        return Ingredient.objects.get_or_create(tenant=self.tenant, name=naam)[0]

    def setUp(self) -> None:
        super().setUp()
        deeg = Recipe.objects.create(
            tenant=self.tenant,
            name="Croissantdeeg",
            final_weight=D("79"),
            batch_g=D("93.57"),
            default_quantity=1,
            rekenwijze="pct",
        )
        for naam, pct, meel in (
            ("Tarwebloem T65", "30", True),
            ("Molino Violet", "70", True),
            ("Water", "46", False),
            ("Desemcultuur", "3", False),
            ("Roomboter", "7", False),
            ("Suiker", "8.5", False),
            ("Zeezout", "1.7", False),
            ("Toerboter", "50", False),
        ):
            RecipeIngredient.objects.create(
                recipe=deeg,
                ingredient=self._ingr(naam),
                percentage=D(pct),
                input_mode="pct",
                is_flour=meel,
            )
        vulling = Recipe.objects.create(
            tenant=self.tenant,
            name="Kaneelvulling",
            batch_g=D("2429"),
            default_quantity=1,
            rekenwijze="gram",
        )
        for naam, gram in (
            ("Rietsuiker", "1619"),
            ("Kaneel", "270"),
            ("Roomboter", "270"),
            ("Water", "270"),
        ):
            RecipeIngredient.objects.create(
                recipe=vulling,
                ingredient=self._ingr(naam),
                amount_grams=D(gram),
                input_mode="gram",
            )
        self.rolls = Recipe.objects.create(
            tenant=self.tenant,
            name="Cinnamonrolls",
            final_weight=D("123.44"),
            batch_g=D("12719.3"),
            default_quantity=87,
            rekenwijze="",
        )
        RecipeComposition.objects.create(
            parent_recipe=self.rolls,
            child_recipe=deeg,
            role=ComponentRole.BASISDEEG,
            display_order=0,
        )
        RecipeComposition.objects.create(
            parent_recipe=self.rolls,
            child_recipe=vulling,
            role="voorbereiding",
            amount_grams=D("2429"),
            display_order=1,
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Cinnamonrolls",
            sku="CINN",
            vat_category=self.vat_laag,
            recipe=self.rolls,
            weight_grams=125,
            is_active=True,
        )
        self.deeg, self.vulling = deeg, vulling

    def _werkvel(self, stuks: int) -> dict[str, Decimal]:
        p = self.product
        ctx = ProductionContext(
            days=[self.day],
            categories=[
                CategoryData(
                    "Koek",
                    0,
                    [
                        ProductData(
                            product_id=p.id,
                            product_name=p.name,
                            has_recipe=True,
                            weight_grams=125,
                            per_day={self.day: DayQuantities(order_qty=stuks, total=stuks)},
                            grand_total=TotalData(order=stuks, total=stuks),
                        )
                    ],
                    {self.day: TotalData()},
                    TotalData(),
                )
            ],
            day_totals={self.day: TotalData()},
            grand_total=TotalData(),
        )
        result = compute_product_calculation_bundle(ctx).results[p.id]
        uit: dict[str, Decimal] = {}
        for c in result.components:
            uit[c.recipe_name] = uit.get(c.recipe_name, D(0)) + sum(
                (i.grams for i in c.ingredients), D(0)
            )
        return uit

    def test_na_omzetting_schaalt_het_werkvel_met_het_aantal(self) -> None:
        """Na de omzetting (R7c, vorm 5) blijft 87 stuks gelijk en is 12 stuks 12/87 daarvan."""
        self.assertEqual(plan_voor(self.rolls).vorm, "5")
        voor_87 = self._werkvel(87)
        maak_eenduidig(self.rolls)
        self.rolls.refresh_from_db()
        self.assertEqual(self.rolls.rekenwijze, "pct")
        koppels = {
            k.child_recipe_id: k for k in RecipeComposition.objects.filter(parent_recipe=self.rolls)
        }
        self.assertEqual(koppels[self.deeg.pk].rekenwijze, "rest")
        self.assertIsNone(koppels[self.vulling.pk].amount_grams)
        self.assertIsNotNone(koppels[self.vulling.pk].percentage)

        na_87 = self._werkvel(87)
        twaalf = self._werkvel(12)
        for tak in ("Kaneelvulling", "Croissantdeeg"):
            with self.subTest(tak=tak):
                self.assertLessEqual(abs(na_87[tak] - voor_87[tak]), D("0.05"))
                self.assertLessEqual(abs(twaalf[tak] - na_87[tak] * 12 / 87), D("0.05"))
        self.assertGreater(twaalf["Croissantdeeg"], twaalf["Kaneelvulling"])

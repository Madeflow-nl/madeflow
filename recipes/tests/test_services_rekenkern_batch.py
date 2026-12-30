"""R16f: de rekenkern rekent met de batch en het productgewicht, niet met het stuksgewicht van het
recept (``final_weight``). Alleen verzonnen recepten en producten."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from django.core.exceptions import ValidationError

from core.test_base import MadeFlowTestCase
from products.models import Product
from recipes.models import Ingredient, Recipe, RecipeIngredient
from recipes.services import recipe_calc
from recipes.services.batch_yield import stuksgewicht_per_batch
from recipes.services.calc import payload_io
from recipes.services.calc.bereken import (
    Bestelling,
    Standaardbatch,
    bereken,
    bereken_product,
    standaardbatch_g,
)
from recipes.tests.harnas.vormen import bouw_internet, bouw_vormen

_Q01 = Decimal("0.01")


def _som(uitkomst: recipe_calc.CalculationResult) -> Decimal:
    return sum((i.grams for c in uitkomst.components for i in c.ingredients), Decimal(0))


class StuksgewichtUitDeBatchTests(MadeFlowTestCase):
    def test_gelijk_aan_de_oude_formule_voor_elk_batchrecept_in_de_proefset(self) -> None:
        recepten = {**bouw_vormen(self.tenant), **bouw_internet(self.tenant)}
        per_batch = {n: r for n, r in recepten.items() if r.batch_invoer and r.final_weight}
        self.assertTrue(per_batch)
        for naam, recept in per_batch.items():
            aantal = recept.default_quantity
            for stuks in (None, aantal, 7):
                with self.subTest(vorm=naam, stuks=stuks):
                    stuk = Decimal(str(recept.final_weight))
                    oud = (stuk * aantal / (stuks or aantal)).quantize(_Q01, rounding=ROUND_HALF_UP)
                    self.assertAlmostEqual(
                        stuksgewicht_per_batch(recept, stuks), oud, delta=Decimal("0.01")
                    )


class BatchReceptTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")

    def _recept(self, naam: str = "Rekenkern", *, stuk: Decimal | None = None) -> Recipe:
        recept = Recipe.objects.create(
            tenant=self.tenant,
            name=naam,
            default_quantity=7,
            batch_invoer=True,
            batch_g=Decimal("1000"),
            final_weight=stuk,
            production_loss=Decimal("5"),
            bake_loss=Decimal("10"),
        )
        RecipeIngredient.objects.create(
            recipe=recept,
            ingredient=self.bloem,
            percentage=100,
            amount_grams=Decimal("1000"),
            input_mode="gram",
            is_flour=True,
        )
        return recept

    def test_rekent_exact_de_getypte_batch_zonder_het_exacte_stuksgewicht(self) -> None:
        self.assertFalse(hasattr(payload_io, "_batch_exact_stuksgewicht"))
        # Een afgerond stuk op het recept dat niet bij de batch past, telt niet mee.
        recept = self._recept(stuk=Decimal("123.45"))
        uitkomst = bereken(recept, Standaardbatch())
        self.assertEqual(_som(uitkomst).quantize(_Q01), Decimal("1000.00"))
        verlies = 1 / (Decimal("0.95") * Decimal("0.90"))
        self.assertEqual(uitkomst.piece_weight, (Decimal("1000") / verlies / 7).quantize(_Q01))

    def test_zonder_stuksgewicht_in_de_database_rekent_gewoon(self) -> None:
        recept = self._recept(stuk=None)
        self.assertEqual(_som(bereken(recept, Standaardbatch())).quantize(_Q01), Decimal("1000"))
        # 1000 x 0,95 x 0,90 / 7 = 122,14.
        self.assertEqual(stuksgewicht_per_batch(recept, None), Decimal("122.14"))
        product = Product.objects.create(
            tenant=self.tenant,
            name="Kern",
            sku="RK-1",
            vat_category=self.vat_laag,
            recipe=recept,
            hele_batches=True,
            stuks_per_batch=4,
        )
        uitkomst = bereken_product(product, 8, hele_batches=True)
        assert isinstance(uitkomst, tuple)
        # Twee hele batches: precies twee keer de batch, zonder afronding van het stuk.
        self.assertEqual(_som(uitkomst[0]).quantize(_Q01), Decimal("2000.00"))

    def test_stuks_over_dagen_rondt_per_dag_af(self) -> None:
        """Koude blik dff5e9997, laag 4: elke dag zijn eigen hele batches, zoals het werkvel."""
        from recipes.services.calc.bereken import stuks_over_dagen

        product = Product.objects.create(
            tenant=self.tenant,
            name="Kern dagen",
            sku="RK-2",
            vat_category=self.vat_laag,
            recipe=self._recept(),
            hele_batches=True,
            stuks_per_batch=4,
        )
        self.assertEqual(stuks_over_dagen(product, [3, 0, 5], hele_batches=True), 12)
        self.assertEqual(stuks_over_dagen(product, [3, 0, 5], hele_batches=False), 8)

    def test_bestelling_zonder_product_bestaat_niet(self) -> None:
        geen: Any = None  # zoals een oude aanroeper zonder product
        with self.assertRaises(ValidationError):
            Bestelling(geen, 1)
        self.assertFalse(hasattr(recipe_calc, "RecipeCalculationService"))

    def test_batch_zonder_aantal_of_met_nul_stuks_weigert(self) -> None:
        recept = self._recept()
        for stuks in (0, -3):
            with self.assertRaises(ValueError):
                stuksgewicht_per_batch(recept, stuks)
        recept.default_quantity = 0
        with self.assertRaises(ValueError):
            stuksgewicht_per_batch(recept, None)

    def test_recept_zonder_batch_heeft_geen_stuk(self) -> None:
        recept = Recipe.objects.create(tenant=self.tenant, name="Leeg", default_quantity=3)
        self.assertIsNone(standaardbatch_g(recept))
        with self.assertRaises(ValueError):
            stuksgewicht_per_batch(recept, None)

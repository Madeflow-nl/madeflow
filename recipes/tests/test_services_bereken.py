"""``bereken(recept, vraag)``: één ingang naar de motor, gelijk aan de wegen van nu (COMMIT_R2a).

Bestelling = het werkvel (``build_product_calculation_bundle``), Standaardbatch = het receptscherm
(sinds R5 de motor op ``batch_g``), Batch = de motor op een doel. Alleen verzonnen recepten.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError

from core.test_base import TwoTenantTestCase
from production.dataclasses import (
    CategoryData,
    DayQuantities,
    ProductData,
    ProductionContext,
    TotalData,
)
from production.services.batch_preparation import build_product_calculation_bundle
from products.models import Product
from recipes.models import Ingredient, Recipe, RecipeIngredient
from recipes.services.calc.bereken import (
    GEEN_STUKSGEWICHT,
    ONGELDIGE_BATCH,
    Bestelling,
    Weigering,
    bereken,
    bereken_product,
    mislukt,
    recept_van,
    stuks_van_de_batch,
)
from recipes.services.productgewicht import kies_hele_batches
from recipes.services.recipe_calc import CalculationResult


def grammen(uitkomst: CalculationResult) -> list[tuple[int, int | None, Decimal]]:
    return [
        (comp.recipe_id, ing.regel_id, ing.grams)
        for comp in uitkomst.components
        for ing in comp.ingredients
    ]


def naar_rato(
    standaard: CalculationResult, bestelling: CalculationResult, tolerantie: float = 0.5
) -> bool:
    """De proefset-stelling (P3): elke regel van de bestelling is de standaardbatch naar rato."""
    if standaard.total_dough_weight <= 0:
        return False
    factor = bestelling.total_dough_weight / standaard.total_dough_weight
    a, b = grammen(standaard), grammen(bestelling)
    if [(r, i) for r, i, _ in a] != [(r, i) for r, i, _ in b]:
        return False
    return all(
        abs(float(ga * factor - gb)) <= tolerantie
        for (_, _, ga), (_, _, gb) in zip(a, b, strict=False)
    )


class BerekenTests(TwoTenantTestCase):
    dag = date(2026, 9, 2)

    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")

    def _recept(self, naam: str, *, batch: bool = True, gewicht: str = "142.86") -> Recipe:
        recept = Recipe.objects.create(
            tenant=self.tenant,
            name=naam,
            final_weight=Decimal(gewicht),
            default_quantity=42,
            batch_invoer=batch,
            production_loss=0,
            bake_loss=0,
        )
        RecipeIngredient.objects.create(
            recipe=recept,
            ingredient=self.bloem,
            percentage=100,
            amount_grams=Decimal(gewicht) * 42,
            input_mode="gram",
            is_flour=True,
        )
        return recept

    def _product(self, naam: str, recept: Recipe | None, **velden: Any) -> Product:
        basis: dict[str, Any] = {"weight_grams": 143, "is_active": True}
        if velden.get("parent") is not None:
            basis["variant_name"] = "Variant"
        product = Product.objects.create(
            tenant=self.tenant,
            name=naam,
            sku=f"BER-{naam}",
            vat_category=self.vat_laag,
            recipe=recept,
            **{**basis, **velden},
        )
        kies_hele_batches(product)  # zoals koppelen (R14a)
        return product

    def _werkvel(self, *items: tuple[Product, int], hele_batches: bool = True) -> Any:
        producten = [
            ProductData(
                product_id=p.id,
                product_name=p.name,
                has_recipe=True,
                weight_grams=p.weight_grams,
                per_day={self.dag: DayQuantities(order_qty=n, total=n)},
                grand_total=TotalData(order=n, total=n),
                parent_id=p.parent_id,
                is_variant=p.parent_id is not None,
            )
            for p, n in items
        ]
        ctx = ProductionContext(
            days=[self.dag],
            categories=[CategoryData("Koek", 0, producten, {self.dag: TotalData()}, TotalData())],
            day_totals={self.dag: TotalData()},
            grand_total=TotalData(),
        )
        return ctx, build_product_calculation_bundle(ctx, complete_batches=hele_batches)

    def _gelijk_aan_werkvel(
        self, product: Product, stuks: int, *, hele_batches: bool = True
    ) -> None:
        ctx, bundel = self._werkvel((product, stuks), hele_batches=hele_batches)
        uitkomst = bereken_product(product, stuks, hele_batches=hele_batches)
        if product.id not in bundel.results:
            self.assertIsInstance(uitkomst, Weigering)
            assert isinstance(uitkomst, Weigering)
            self.assertEqual([w.message for w in ctx.warnings], [uitkomst.bericht])
            return
        assert isinstance(uitkomst, tuple)
        self.assertEqual(uitkomst[0], bundel.results[product.id])
        self.assertEqual(uitkomst[1], bundel.batch_plans.get(product.id))
        recept = recept_van(product)
        assert recept is not None
        vraag = Bestelling(product, stuks, hele_batches)
        self.assertEqual(bereken(recept, vraag), bundel.results[product.id])

    def test_bestelling_is_het_werkvel_per_stuk_en_in_hele_batches(self) -> None:
        self._gelijk_aan_werkvel(self._product("Boterkoek", self._recept("Boterkoek")), 43)
        gewoon = self._product("Gewoon", self._recept("Gewoon", batch=False), weight_grams=501)
        self._gelijk_aan_werkvel(gewoon, 2)
        self._gelijk_aan_werkvel(gewoon, 2, hele_batches=False)
        rond = self._product("Rond", self._recept("Rondbasis"), stuks_per_batch=4)
        self._gelijk_aan_werkvel(rond, 5)

    def test_bestelling_variant_onder_het_recept_van_de_ouder(self) -> None:
        ouder = self._product("Hoofd", self._recept("Batchbasis"))
        per_stuk = self._product("Maat", None, weight_grams=400, parent=ouder)
        self._gelijk_aan_werkvel(per_stuk, 22)
        batch = self._product("Maat 21", None, weight_grams=400, parent=ouder, stuks_per_batch=21)
        self._gelijk_aan_werkvel(batch, 22)

    def test_bestelling_zonder_gewicht_of_met_ongeldige_batch_weigert_zoals_het_werkvel(
        self,
    ) -> None:
        leeg = self._product("Leeg", self._recept("Leeg"), weight_grams=None)
        self._gelijk_aan_werkvel(leeg, 42)
        uitkomst = bereken_product(leeg, 42, hele_batches=True)
        self.assertEqual(uitkomst, Weigering(GEEN_STUKSGEWICHT))
        kapot = self._recept("Kapot")
        Recipe.objects.filter(pk=kapot.pk).update(default_quantity=0)
        kapot.refresh_from_db()
        product = self._product("Kapot", kapot)
        self._gelijk_aan_werkvel(product, 43)
        self.assertEqual(
            bereken_product(product, 43, hele_batches=True),
            Weigering(ONGELDIGE_BATCH),
        )
        with self.assertRaisesMessage(ValidationError, ONGELDIGE_BATCH):
            bereken(kapot, Bestelling(product, 43, True))

    def test_meer_producten_zonder_eigen_aantal_rekenen_per_stuk(self) -> None:
        recept = self._recept("Kokosbasis")
        self._product("Groot", recept, weight_grams=51)
        klein = self._product("Klein", recept, weight_grams=12)
        uitkomst = bereken_product(klein, 100, hele_batches=True)
        assert isinstance(uitkomst, tuple)
        self.assertIsNone(uitkomst[1])
        self.assertEqual(uitkomst[0].piece_weight, Decimal("12"))

    def test_bestelling_zonder_product_bestaat_niet(self) -> None:
        # R16f: de rekenkern kent geen stuksgewicht van het recept; per stuk = per product.
        geen: Any = None  # zoals een oude aanroeper zonder product
        with self.assertRaises(ValidationError):
            Bestelling(geen, 3)

    def test_stuks_van_de_batch_is_de_batch_gedeeld_door_het_aantal(self) -> None:
        recept = self._recept("Los", batch=False, gewicht="500")
        uitkomst = stuks_van_de_batch(recept, 3)
        self.assertEqual((uitkomst.quantity, uitkomst.piece_weight), (3, Decimal("500.00")))

    def test_andere_bakkerij_weigert_zonder_te_rekenen(self) -> None:
        recept = self._recept("Eigen")
        vreemd = Product.objects.create(
            tenant=self.other_tenant,
            name="Vreemd",
            sku="BER-VREEMD",
            vat_category=self.other_vat_laag,
            weight_grams=100,
        )
        with self.assertNumQueries(0), self.assertRaises(ValidationError):
            bereken(recept, Bestelling(vreemd, 3))
        # Een product met een recept van een andere bakkerij (bijvoorbeeld via de ouder).
        Product.objects.filter(pk=vreemd.pk).update(recipe=recept)
        vreemd.refresh_from_db()
        with self.assertRaises(ValidationError):
            bereken_product(vreemd, 3, hele_batches=False)
        anders = self._product("Ander recept", self._recept("Ander"))
        with self.assertRaisesMessage(ValidationError, "niet met dit recept"):
            bereken(recept, Bestelling(anders, 3))

    def test_motorfout_geeft_de_waarschuwing_van_het_werkvel(self) -> None:
        recept = self._recept("Fout", batch=False)
        product = self._product("Fout", recept)

        def kapotte_motor(**_: Any) -> CalculationResult:
            raise ValueError("kring")

        self.assertEqual(
            bereken_product(product, 3, hele_batches=False, rekenaar=kapotte_motor),
            Weigering(mislukt(recept)),
        )
        self.assertIsNone(bereken_product(self._product("Zonder", None), 3, hele_batches=False))

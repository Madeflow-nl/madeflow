"""Verlies is een percentage van het deeg (besluit productowner 10 dec 2026, "2a").

Afwegen = verkoopgewicht / (1 - verlies): 600 g met 15 % productieverlies weegt 705,88 g deeg af
(op het werkvel 706 g), met 10 % bakverlies 666,67 g. Tot 10 dec 2026 was het verkoop x (1 + verlies).
Eén functie (``calc/verlies.verliesfactor``); werkvel, receptscherm, deegpot en planning tonen
hetzelfde getal.
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from core.test_base import TwoTenantTestCase
from production.dataclasses import (
    CategoryData,
    DayQuantities,
    ProductData,
    ProductionContext,
    TotalData,
)
from production.services.preparation import compute_product_calculation_bundle
from products.models import Product
from products.services.dough_weight import dough_grams_for
from recipes.models import Ingredient, Recipe, RecipeIngredient
from recipes.services.calc.pas_toe.stuk import zet_verlies
from recipes.services.calc.pas_toe.vorm import Geweigerd, ZetVerlies
from recipes.services.calc.verlies import opbrengst, verliesfactor
from recipes.services.productgewicht import kies_hele_batches
from recipes.services.rekenblad_producten import rekenblad_producten

_Q01 = Decimal("0.01")


def _gram(waarde: Decimal) -> Decimal:
    return waarde.quantize(_Q01, rounding=ROUND_HALF_UP)


class VerliesfactorVanHetDeegTests(TwoTenantTestCase):
    def test_600_gram_met_15_procent_productieverlies(self) -> None:
        deeg = Decimal("600") * verliesfactor(Decimal("15"), Decimal("0"))
        self.assertEqual(_gram(deeg), Decimal("705.88"))
        self.assertEqual(deeg.quantize(Decimal("1"), rounding=ROUND_HALF_UP), Decimal("706"))

    def test_600_gram_met_10_procent_bakverlies(self) -> None:
        deeg = Decimal("600") * verliesfactor(Decimal("0"), Decimal("10"))
        self.assertEqual(_gram(deeg), Decimal("666.67"))
        self.assertEqual(deeg.quantize(Decimal("1"), rounding=ROUND_HALF_UP), Decimal("667"))

    def test_beide_verliezen_vermenigvuldigen(self) -> None:
        factor = verliesfactor(Decimal("5"), Decimal("10"))
        self.assertEqual(factor, 1 / (Decimal("0.95") * Decimal("0.90")))
        self.assertEqual(_gram(opbrengst(Decimal("1000") * factor, Decimal("5"), Decimal("10"))),
                         Decimal("1000.00"))  # fmt: skip

    def test_100_procent_verlies_weigert(self) -> None:
        for p, b in ((Decimal("100"), Decimal("0")), (Decimal("0"), Decimal("100"))):
            with self.assertRaises(ValueError):
                verliesfactor(p, b)

    def test_scherm_weigert_100_procent(self) -> None:
        from recipes.services.calc.pas_toe.vorm import Vorm

        vorm = Vorm(
            recept_id=1,
            tenant_id=self.tenant.pk,
            rekenwijze="gram",
            regels=(),
            koppels=(),
            batch_g=Decimal("1000"),
            stuk=Decimal("850"),
            aantal=1,
            productieverlies=Decimal("15"),
            bakverlies=Decimal("0"),
            standaardverlies=(Decimal("0"), Decimal("0")),
            per_batch=False,
        )
        uit = zet_verlies(vorm, ZetVerlies(productie=Decimal("100"), bak=None))
        self.assertIsInstance(uit, Geweigerd)


class OveralHetzelfdeGetalTests(TwoTenantTestCase):
    """Werkvel, receptscherm ("Wat maak je per keer"), deegpot en planning: 706 g voor 600 g bij
    15 % productieverlies."""

    dag = date(2026, 9, 2)

    def setUp(self) -> None:
        super().setUp()
        bloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.recept = Recipe.objects.create(
            tenant=self.tenant,
            name="Verliesbrood",
            final_weight=Decimal("600"),
            batch_g=Decimal("705.88"),
            default_quantity=1,
            batch_invoer=False,
            production_loss=Decimal("15"),
            bake_loss=Decimal("0"),
        )
        RecipeIngredient.objects.create(
            recipe=self.recept,
            ingredient=bloem,
            percentage=100,
            amount_grams=Decimal("705.88"),
            input_mode="gram",
            is_flour=True,
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Verliesbrood",
            sku="VERLIES-600",
            vat_category=self.vat_laag,
            recipe=self.recept,
            weight_grams=600,
            is_active=True,
        )
        kies_hele_batches(self.product)

    def _planning(self) -> Decimal:
        p = self.product
        ctx = ProductionContext(
            days=[self.dag],
            categories=[
                CategoryData(
                    "Brood",
                    0,
                    [
                        ProductData(
                            product_id=p.id,
                            product_name=p.name,
                            has_recipe=True,
                            weight_grams=p.weight_grams,
                            per_day={self.dag: DayQuantities(order_qty=1, total=1)},
                            grand_total=TotalData(order=1, total=1),
                        )
                    ],
                    {self.dag: TotalData()},
                    TotalData(),
                )
            ],
            day_totals={self.dag: TotalData()},
            grand_total=TotalData(),
        )
        return compute_product_calculation_bundle(ctx).results[p.id].total_dough_weight

    def test_werkvel_receptscherm_deegpot_en_planning_zijn_gelijk(self) -> None:
        scherm = Decimal(str(rekenblad_producten(self.recept)[0]["afwegen"]))
        deegpot = dough_grams_for(self.product)
        planning = _gram(self._planning())
        self.assertEqual(scherm, Decimal("705.88"))
        self.assertEqual(deegpot, Decimal("705.88"))
        self.assertEqual(planning, Decimal("705.88"))
        self.assertEqual(rekenblad_producten(self.recept)[0]["verlies_pct"], 15.0)


class MigratieStukTests(TwoTenantTestCase):
    """0056: alleen ``final_weight`` gaat naar rato van de twee factoren; de batch blijft."""

    def test_stuk_naar_rato_en_terug(self) -> None:
        import importlib

        from django.apps import apps

        mig = importlib.import_module("recipes.migrations.0056_stuk_met_verlies_van_het_deeg")
        recept = Recipe.objects.create(
            tenant=self.tenant,
            name="Migratiebrood",
            final_weight=Decimal("800"),
            batch_g=Decimal("920"),
            default_quantity=1,
            production_loss=Decimal("15"),
            bake_loss=Decimal("0"),
        )
        honderd = Recipe.objects.create(
            tenant=self.tenant,
            name="Alles weg",
            final_weight=Decimal("500"),
            default_quantity=1,
            production_loss=Decimal("100"),
            bake_loss=Decimal("0"),
        )
        mig.vooruit(apps, None)
        recept.refresh_from_db()
        honderd.refresh_from_db()
        # 920 g deeg met 15 % van het deeg weg: 782 g (was 920 / 1,15 = 800).
        self.assertEqual(recept.final_weight, Decimal("782.00"))
        self.assertEqual(recept.batch_g, Decimal("920"))
        self.assertEqual(honderd.final_weight, Decimal("500"))
        mig.terug(apps, None)
        recept.refresh_from_db()
        self.assertEqual(recept.final_weight, Decimal("800.00"))

"""schrijf_regels en schrijf_koppels schrijven alleen het verschil (ADR-0027)."""

from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import connection
from django.test.utils import CaptureQueriesContext

from core.test_base import TwoTenantTestCase
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.services.calc.schrijf import (
    GewensteRegel,
    GewenstKoppel,
    schrijf_koppels,
    schrijf_regels,
)

D = Decimal


class SchrijfRegelsTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.create(tenant=self.tenant, name="Bloem t", category="bloem")
        self.water = Ingredient.objects.create(
            tenant=self.tenant, name="Water t", category="vloeistof"
        )
        self.zout = Ingredient.objects.create(tenant=self.tenant, name="Zout t", category="zout")
        self.recept = Recipe.objects.create(tenant=self.tenant, name="Brood", input_mode="pct")
        for volgorde, (ing, pct, meel) in enumerate(
            [(self.bloem, "100", True), (self.water, "65", False), (self.zout, "2", False)]
        ):
            RecipeIngredient.objects.create(
                recipe=self.recept,
                ingredient=ing,
                percentage=D(pct),
                input_mode="pct",
                is_flour=meel,
                display_order=volgorde,
            )

    def _gewenst(self) -> list[GewensteRegel]:
        return [
            GewensteRegel(
                ingredient_id=ri.ingredient_id,
                percentage=ri.percentage,
                amount_grams=ri.amount_grams,
                input_mode=ri.input_mode,
                is_flour=ri.is_flour,
                is_weekwater=ri.is_weekwater,
                display_order=ri.display_order,
            )
            for ri in self.recept.recipe_ingredients.order_by("display_order", "pk")
        ]

    def _sleutels(self) -> list[int]:
        return list(
            self.recept.recipe_ingredients.order_by("display_order", "pk").values_list(
                "pk", flat=True
            )
        )

    def _schrijvende_queries(self, ctx: CaptureQueriesContext) -> list[str]:
        return [
            q["sql"]
            for q in ctx.captured_queries
            if q["sql"].lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))
        ]

    def test_zelfde_vorm_schrijft_niets(self) -> None:
        voor = self._sleutels()
        with CaptureQueriesContext(connection) as ctx:
            verschil = schrijf_regels(self.recept, self._gewenst())
        self.assertFalse(verschil.iets)
        self.assertEqual(self._schrijvende_queries(ctx), [])
        self.assertEqual(self._sleutels(), voor)

    def test_andere_schrijfwijze_van_hetzelfde_getal_schrijft_niets(self) -> None:
        gewenst = self._gewenst()
        gewenst[1] = GewensteRegel(
            ingredient_id=self.water.pk,
            percentage=D("65.00000001"),
            amount_grams=None,
            input_mode="pct",
            is_flour=False,
            display_order=1,
        )
        with CaptureQueriesContext(connection) as ctx:
            verschil = schrijf_regels(self.recept, gewenst)
        self.assertFalse(verschil.iets)
        self.assertEqual(self._schrijvende_queries(ctx), [])

    def test_een_gewijzigde_regel_werkt_een_rij_bij(self) -> None:
        voor = self._sleutels()
        gewenst = self._gewenst()
        gewenst[1] = GewensteRegel(
            ingredient_id=self.water.pk,
            percentage=D("70"),
            amount_grams=None,
            input_mode="pct",
            is_flour=False,
            display_order=1,
        )
        verschil = schrijf_regels(self.recept, gewenst)
        self.assertEqual((verschil.bijgewerkt, verschil.toegevoegd, verschil.verwijderd), (1, 0, 0))
        self.assertEqual(self._sleutels(), voor)
        self.assertEqual(
            self.recept.recipe_ingredients.get(ingredient=self.water).percentage, D("70")
        )

    def test_toevoegen_en_verwijderen(self) -> None:
        zaad = Ingredient.objects.create(tenant=self.tenant, name="Zaad t", category="overig")
        gewenst = [g for g in self._gewenst() if g.ingredient_id != self.zout.pk]
        gewenst.append(
            GewensteRegel(
                ingredient_id=zaad.pk,
                percentage=D("5"),
                amount_grams=None,
                input_mode="pct",
                is_flour=False,
                display_order=3,
            )
        )
        verschil = schrijf_regels(self.recept, gewenst)
        self.assertEqual((verschil.bijgewerkt, verschil.toegevoegd, verschil.verwijderd), (0, 1, 1))
        namen = list(
            self.recept.recipe_ingredients.order_by("display_order").values_list(
                "ingredient__name", flat=True
            )
        )
        self.assertEqual(namen, ["Bloem t", "Water t", "Zaad t"])

    def test_lege_vorm_verwijdert_alles(self) -> None:
        verschil = schrijf_regels(self.recept, [])
        self.assertEqual(verschil.verwijderd, 3)
        self.assertEqual(self.recept.recipe_ingredients.count(), 0)

    def test_dubbel_ingredient_houdt_twee_stabiele_rijen(self) -> None:
        RecipeIngredient.objects.create(
            recipe=self.recept,
            ingredient=self.water,
            percentage=D("5"),
            input_mode="pct",
            is_flour=False,
            display_order=3,
        )
        voor = self._sleutels()
        gewenst = self._gewenst()
        self.assertFalse(schrijf_regels(self.recept, gewenst).iets)
        gewenst[3] = GewensteRegel(
            ingredient_id=self.water.pk,
            percentage=D("6"),
            amount_grams=None,
            input_mode="pct",
            is_flour=False,
            display_order=3,
        )
        verschil = schrijf_regels(self.recept, gewenst)
        self.assertEqual(verschil.bijgewerkt, 1)
        self.assertEqual(self._sleutels(), voor)
        waters = list(
            self.recept.recipe_ingredients.filter(ingredient=self.water)
            .order_by("display_order")
            .values_list("percentage", flat=True)
        )
        self.assertEqual(waters, [D("65"), D("6")])

    def test_ingredient_van_een_andere_bakkerij_wordt_geweigerd(self) -> None:
        vreemd = Ingredient.objects.create(
            tenant=self.other_tenant, name="Vreemd", category="overig"
        )
        gewenst = self._gewenst() + [
            GewensteRegel(
                ingredient_id=vreemd.pk,
                percentage=D("1"),
                amount_grams=None,
                input_mode="pct",
                is_flour=False,
                display_order=9,
            )
        ]
        with self.assertRaises(ValidationError):
            schrijf_regels(self.recept, gewenst)
        self.assertEqual(self.recept.recipe_ingredients.count(), 3)


class SchrijfKoppelsTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.recept = Recipe.objects.create(tenant=self.tenant, name="Brood k")
        self.desem = Recipe.objects.create(tenant=self.tenant, name="Desem k")
        self.soaker = Recipe.objects.create(tenant=self.tenant, name="Soaker k")
        self.koppel = RecipeComposition.objects.create(
            parent_recipe=self.recept,
            child_recipe=self.desem,
            role="voorbereiding",
            percentage=D("20"),
            is_main_dough_ingredient=True,
            display_order=0,
        )

    def _desem(self, **anders: object) -> GewenstKoppel:
        basis: dict[str, object] = {
            "child_recipe_id": self.desem.pk,
            "role": "voorbereiding",
            "is_main_dough_ingredient": True,
            "amount_grams": None,
            "percentage": D("20"),
            "display_order": 0,
        }
        return GewenstKoppel(**{**basis, **anders})  # type: ignore[arg-type]

    def test_zelfde_vorm_schrijft_niets(self) -> None:
        with CaptureQueriesContext(connection) as ctx:
            verschil = schrijf_koppels(self.recept, [self._desem()])
        self.assertFalse(verschil.iets)
        schrijvend = [
            q["sql"]
            for q in ctx.captured_queries
            if q["sql"].lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))
        ]
        self.assertEqual(schrijvend, [])
        self.assertEqual(
            RecipeComposition.objects.get(parent_recipe=self.recept).pk, self.koppel.pk
        )

    def test_wijzigen_toevoegen_verwijderen(self) -> None:
        verschil = schrijf_koppels(
            self.recept,
            [
                self._desem(percentage=D("25")),
                GewenstKoppel(
                    child_recipe_id=self.soaker.pk,
                    role="voorbereiding",
                    amount_grams=D("300"),
                    display_order=1,
                ),
            ],
        )
        self.assertEqual((verschil.bijgewerkt, verschil.toegevoegd, verschil.verwijderd), (1, 1, 0))
        self.koppel.refresh_from_db()
        self.assertEqual(self.koppel.percentage, D("25"))

        verschil = schrijf_koppels(self.recept, [self._desem(percentage=D("25"))])
        self.assertEqual((verschil.bijgewerkt, verschil.toegevoegd, verschil.verwijderd), (0, 0, 1))
        self.assertEqual(RecipeComposition.objects.filter(parent_recipe=self.recept).count(), 1)

    def test_subrecept_van_een_andere_bakkerij_wordt_geweigerd(self) -> None:
        vreemd = Recipe.objects.create(tenant=self.other_tenant, name="Vreemd k")
        with self.assertRaises(ValidationError):
            schrijf_koppels(
                self.recept,
                [self._desem(), GewenstKoppel(child_recipe_id=vreemd.pk, role="voorbereiding")],
            )
        self.assertEqual(RecipeComposition.objects.filter(parent_recipe=self.recept).count(), 1)

    def test_dubbel_en_zichzelf_worden_geweigerd(self) -> None:
        with self.assertRaises(ValidationError):
            schrijf_koppels(self.recept, [self._desem(), self._desem()])
        with self.assertRaises(ValidationError):
            schrijf_koppels(
                self.recept, [GewenstKoppel(child_recipe_id=self.recept.pk, role="voorbereiding")]
            )

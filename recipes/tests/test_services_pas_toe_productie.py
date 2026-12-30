"""``pas_toe/productie.py`` (COMMIT_R6f): de vorm om op te rekenen, de productievorm en de
regels van een subrecept via de ouder (V-kindregel). Verzonnen recepten."""

from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError

from core.test_base import TwoTenantTestCase
from recipes.constants import ComponentRole, Rekenwijze
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.services.calc.pas_toe.invoer import ProductieIn, RegelIn, wijzigingen_uit_kindregels
from recipes.services.calc.pas_toe.productie import (
    kindregels_in,
    lees_vorm,
    productie_vorm,
    sla_kindregel_op,
)
from recipes.services.calc.pas_toe.vorm import ZetRegel

D = Decimal


class ProductieModuleTests(TwoTenantTestCase):
    """V-kindregel: een regel van een subrecept met één ouder, gewijzigd in de ouder."""

    def setUp(self) -> None:
        super().setUp()
        self.meel = Ingredient.objects.create(tenant=self.tenant, name="KR-meel", category="meel")
        self.water = Ingredient.objects.create(tenant=self.tenant, name="KR-water")
        self.suiker = Ingredient.objects.create(tenant=self.tenant, name="KR-suiker")
        # Een vulling in grammen (100 + 100) aan een brood met 1000 g meel, koppel 20 %.
        self.vulling = Recipe.objects.create(
            tenant=self.tenant, name="KR-vulling", rekenwijze=Rekenwijze.GRAM, batch_g=D("200")
        )
        for volgorde, ing in enumerate((self.water, self.suiker)):
            RecipeIngredient.objects.create(
                recipe=self.vulling,
                ingredient=ing,
                amount_grams=D("100"),
                input_mode="gram",
                display_order=volgorde,
            )
        self.brood = Recipe.objects.create(
            tenant=self.tenant,
            name="KR-brood",
            rekenwijze=Rekenwijze.PCT,
            batch_g=D("1800"),
            final_weight=D("180"),
            default_quantity=10,
            production_loss=D("0"),
            bake_loss=D("0"),
        )
        RecipeIngredient.objects.create(
            recipe=self.brood, ingredient=self.meel, percentage=D("100"), is_flour=True
        )
        RecipeIngredient.objects.create(
            recipe=self.brood, ingredient=self.water, percentage=D("60"), display_order=1
        )
        RecipeComposition.objects.create(
            parent_recipe=self.brood,
            child_recipe=self.vulling,
            role=ComponentRole.VOORBEREIDING,
            percentage=D("20"),
            rekenwijze=Rekenwijze.PCT,
            display_order=2,
        )

    def _kind(self, water: str, suiker: str = "100") -> list[dict[str, object]]:
        return [
            {"ingredient_id": self.water.pk, "ingredient_name": "KR-water", "amount_grams": water},
            {
                "ingredient_id": self.suiker.pk,
                "ingredient_name": "KR-suiker",
                "amount_grams": suiker,
            },
        ]

    def test_v_kindregel_gram_komt_terug_en_het_koppel_groeit_mee(self) -> None:
        self.assertTrue(sla_kindregel_op(self.brood, self.vulling, self.tenant, self._kind("150")))
        vulling = Recipe.objects.get(pk=self.vulling.pk)
        self.assertEqual(vulling.batch_g, D("250.00"))
        self.assertEqual(
            vulling.recipe_ingredients.get(ingredient=self.water).amount_grams, D("150.00")
        )
        brood = Recipe.objects.get(pk=self.brood.pk)
        self.assertEqual((brood.components.get().percentage, brood.batch_g), (D("25"), D("1850")))

    def test_g8_ongewijzigd_kind_schrijft_niets(self) -> None:
        voor = Recipe.objects.get(pk=self.vulling.pk).updated_at
        self.assertFalse(sla_kindregel_op(self.brood, self.vulling, self.tenant, self._kind("100")))
        self.assertEqual(Recipe.objects.get(pk=self.vulling.pk).updated_at, voor)

    def test_gedeeld_alleen_in_een_proef(self) -> None:
        ander = Recipe.objects.create(tenant=self.tenant, name="KR-ander", rekenwijze="gram")
        RecipeComposition.objects.create(
            parent_recipe=ander,
            child_recipe=self.vulling,
            role=ComponentRole.VOORBEREIDING,
            amount_grams=D("200"),
            rekenwijze=Rekenwijze.GRAM,
        )
        with self.assertRaisesMessage(ValidationError, "ook in een ander recept"):
            sla_kindregel_op(self.brood, self.vulling, self.tenant, self._kind("150"))
        self.assertEqual(Recipe.objects.get(pk=self.vulling.pk).batch_g, D("200"))
        self.assertTrue(
            sla_kindregel_op(
                self.brood, self.vulling, self.tenant, self._kind("150"), gedeeld_toegestaan=True
            )
        )
        # Op het subrecept zelf: het koppel in deze ouder blijft.
        brood = Recipe.objects.get(pk=self.brood.pk)
        self.assertEqual(brood.components.get().percentage, D("20"))

    def test_lees_vorm_en_productie_vorm(self) -> None:
        Recipe.objects.filter(pk=self.brood.pk).update(batch_g=None, rekenwijze="")
        leeg = Recipe.objects.get(pk=self.brood.pk)
        vorm = lees_vorm(leeg, met_kinderen=True)
        self.assertEqual(vorm.rekenwijze, Rekenwijze.PCT)
        self.assertEqual([k.recept_id for k in vorm.kinderen], [self.vulling.pk])
        nieuw, regels_mee = productie_vorm(leeg, ProductieIn(aantal=5))
        self.assertFalse(regels_mee)
        self.assertEqual((nieuw.aantal, nieuw.stuk), (5, D("180")))

    def test_kindregels_in_en_wijzigingen(self) -> None:
        regels = kindregels_in(self.vulling, self.tenant, self._kind("100", "130"))
        self.assertEqual(
            regels,
            [
                RegelIn(self.water.pk, None, D("100"), False, False, "pct"),
                RegelIn(self.suiker.pk, None, D("130"), False, False, "gram"),
            ],
        )
        sleutel = self.vulling.recipe_ingredients.get(ingredient=self.suiker).pk
        self.assertEqual(
            wijzigingen_uit_kindregels(lees_vorm(self.vulling), regels),
            [ZetRegel(sleutel, "gram", D("130"))],
        )

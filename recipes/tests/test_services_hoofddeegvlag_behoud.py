"""Opslaan laat de vlag "voordeeg is hoofddeeg" staan als de aanroeper hem niet meestuurt.

Tot 4 dec 2026 stuurde het receptscherm de vlag nooit mee; de server viel terug op False en
zette hem bij elke opslag uit (seed krakeling: Pain de campagne, Desembrood volkoren).
"""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.serializers.recipe_crud import RecipeComponentInputSerializer
from recipes.services.recipe_create import ComponentInput, IngredientInput
from recipes.services.recipe_structure_update import update_recipe_structure
from recipes.views.recipe_crud_helpers import _parse_components


class HoofddeegvlagBehoudTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        bloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.brood = Recipe.objects.create(
            tenant=self.tenant, name="Testbrood", final_weight=Decimal("700"), input_mode="pct"
        )
        RecipeIngredient.objects.create(
            recipe=self.brood, ingredient=bloem, percentage=Decimal("100"), is_flour=True
        )
        self.voordeeg = Recipe.objects.create(tenant=self.tenant, name="Testvoordeeg")
        RecipeIngredient.objects.create(
            recipe=self.voordeeg, ingredient=bloem, percentage=Decimal("100"), is_flour=True
        )
        self.koppeling(vlag=True)

    def koppeling(self, *, vlag: bool) -> None:
        RecipeComposition.objects.filter(parent_recipe=self.brood).delete()
        RecipeComposition.objects.create(
            parent_recipe=self.brood,
            child_recipe=self.voordeeg,
            role="voorbereiding",
            is_main_dough_ingredient=vlag,
            percentage=Decimal("36"),
        )

    def sla_op(self, vlag: bool | None, kind: Recipe | None = None) -> RecipeComposition:
        self.brood.refresh_from_db()
        update_recipe_structure(
            recipe=self.brood,
            tenant=self.tenant,
            name=self.brood.name,
            ingredient_inputs=[
                IngredientInput(
                    ingredient_name="Tarwebloem", percentage=Decimal("100"), is_flour=True
                )
            ],
            component_inputs=[
                ComponentInput(
                    child_recipe_id=(kind or self.voordeeg).pk,
                    role="voorbereiding",
                    is_main_dough_ingredient=vlag,
                    percentage=Decimal("36"),
                )
            ],
            loaded_updated_at=self.brood.updated_at,
        )
        return RecipeComposition.objects.get(parent_recipe=self.brood)

    def test_niet_meegestuurd_houdt_de_vlag_die_er_stond(self) -> None:
        self.assertTrue(self.sla_op(None).is_main_dough_ingredient)

    def test_niet_meegestuurd_houdt_ook_een_vlag_die_uit_stond(self) -> None:
        self.koppeling(vlag=False)
        self.assertFalse(self.sla_op(None).is_main_dough_ingredient)

    def test_uitdrukkelijk_meegestuurd_wint(self) -> None:
        self.assertFalse(self.sla_op(False).is_main_dough_ingredient)
        self.assertTrue(self.sla_op(True).is_main_dough_ingredient)

    def test_nieuwe_koppeling_zonder_vlag_wordt_geen_hoofddeeg(self) -> None:
        ander = Recipe.objects.create(tenant=self.tenant, name="Ander testvoordeeg")
        self.assertIs(self.sla_op(None, kind=ander).is_main_dough_ingredient, False)

    def test_serializer_en_parser_geven_niet_gestuurd_door_als_none(self) -> None:
        serializer = RecipeComponentInputSerializer(data={"child_recipe_id": self.voordeeg.pk})
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertIsNone(serializer.validated_data["is_main_dough_ingredient"])
        parsed = _parse_components([dict(serializer.validated_data)])
        self.assertIsNone(parsed[0].is_main_dough_ingredient)

    def test_vlag_van_een_ander_recept_lekt_niet(self) -> None:
        """De vorige vlag wordt per ouder gelezen: een ander brood met hetzelfde voordeeg telt niet."""
        ander_brood = Recipe.objects.create(tenant=self.tenant, name="Ander testbrood")
        RecipeComposition.objects.create(
            parent_recipe=ander_brood,
            child_recipe=self.voordeeg,
            role="voorbereiding",
            is_main_dough_ingredient=True,
            percentage=Decimal("10"),
        )
        self.koppeling(vlag=False)
        self.assertFalse(self.sla_op(None).is_main_dough_ingredient)

    def test_vorige_hoofddeegvlaggen_leest_de_stand_per_subrecept(self) -> None:
        from recipes.services.recipe_update import vorige_hoofddeegvlaggen

        self.assertEqual(vorige_hoofddeegvlaggen(self.brood), {self.voordeeg.pk: True})
        self.koppeling(vlag=False)
        self.assertEqual(vorige_hoofddeegvlaggen(self.brood), {self.voordeeg.pk: False})

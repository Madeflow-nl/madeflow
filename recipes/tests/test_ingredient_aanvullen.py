"""Aandacht nodig en de receptmelding tellen onbevestigde allergenen mee (nieuw-ingrediënt-modal)."""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from recipes.models import Ingredient, Recipe, RecipeIngredient
from recipes.services.ingredient_crud import get_or_create_ingredient
from recipes.services.recipe_allergens import aggregate_recipe_allergens
from recipes.services.recipe_detail_context import recipe_detail_context


class AanvullenTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.recept = Recipe.objects.create(
            tenant=self.tenant, name="Boerenbrood", final_weight=Decimal("1000")
        )

    def _regel(self, ingredient: Ingredient, gram: str = "100") -> None:
        RecipeIngredient.objects.create(
            recipe=self.recept, ingredient=ingredient, amount_grams=Decimal(gram), display_order=0
        )

    def test_onbevestigd_ingredient_staat_bij_aanvullen_met_wat_ontbreekt(self) -> None:
        nieuw, _ = get_or_create_ingredient(self.tenant, "Tonkabonen")
        self._regel(nieuw)
        items = aggregate_recipe_allergens(self.recept)["unconfirmed"]
        self.assertEqual([i["name"] for i in items], ["Tonkabonen"])
        self.assertEqual(items[0]["ontbreekt"], ["allergenen", "voeding", "prijs"])

    def test_bevestigd_of_bestaand_ingredient_telt_niet_mee(self) -> None:
        oud = Ingredient.objects.create(tenant=self.tenant, name="Oud ingrediënt")
        self._regel(oud)
        self.assertEqual(aggregate_recipe_allergens(self.recept)["unconfirmed"], [])

    def test_prijs_ingevuld_staat_niet_meer_bij_ontbreekt(self) -> None:
        nieuw, _ = get_or_create_ingredient(self.tenant, "Tonkabonen")
        nieuw.cost_per_kg = Decimal("120.00")
        nieuw.save()
        self._regel(nieuw)
        items = aggregate_recipe_allergens(self.recept)["unconfirmed"]
        self.assertNotIn("prijs", items[0]["ontbreekt"])

    def test_subrecept_telt_mee_en_dubbele_ingredienten_eenmaal(self) -> None:
        from recipes.models import RecipeComposition

        nieuw, _ = get_or_create_ingredient(self.tenant, "Tonkabonen")
        kind = Recipe.objects.create(
            tenant=self.tenant, name="Voordeeg", final_weight=Decimal("500")
        )
        RecipeIngredient.objects.create(
            recipe=kind, ingredient=nieuw, amount_grams=Decimal("5"), display_order=0
        )
        RecipeComposition.objects.create(
            parent_recipe=self.recept, child_recipe=kind, display_order=0
        )
        self._regel(nieuw)
        items = aggregate_recipe_allergens(self.recept)["unconfirmed"]
        self.assertEqual(len(items), 1)

    def test_detail_context_geeft_ingredients_aanvullen(self) -> None:
        nieuw, _ = get_or_create_ingredient(self.tenant, "Tonkabonen")
        self._regel(nieuw)
        context = recipe_detail_context(self.recept, self.tenant)
        self.assertEqual([i["name"] for i in context["ingredients_aanvullen"]], ["Tonkabonen"])


class AandachtNodigListTests(MadeFlowTestCase):
    def test_onbevestigd_ingredient_in_gebruik_telt_voor_aandacht_nodig(self) -> None:
        nieuw, _ = get_or_create_ingredient(self.tenant, "Tonkabonen")
        nieuw.allergen_free = False
        nieuw.allergens = ["nuts"]
        nieuw.cost_per_kg = Decimal("1.00")
        nieuw.save()
        recept = Recipe.objects.create(tenant=self.tenant, name="R", final_weight=Decimal("100"))
        RecipeIngredient.objects.create(
            recipe=recept, ingredient=nieuw, amount_grams=Decimal("5"), display_order=0
        )
        resp = self.client.get("/recipes/ingredienten/")
        self.assertEqual(resp.status_code, 200)
        data = [i for i in resp.context["ingredients_data"] if i["name"] == "Tonkabonen"][0]
        self.assertTrue(data["allergens_unconfirmed"])
        self.assertGreaterEqual(resp.context["needs_attention_count"], 1)


class ModalBedradingTests(MadeFlowTestCase):
    """De pagina's laden de modal en binden hem aan de naam-invoer en de Aanvullen-knoppen."""

    def test_receptscherm_laadt_de_modal_en_bindt_de_naaminvoer(self) -> None:
        recept = Recipe.objects.create(tenant=self.tenant, name="R", final_weight=Decimal("100"))
        resp = self.client.get(f"/recipes/{recept.pk}/")
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn("js/nieuw-ingredient-modal.js", html)
        self.assertIn("css/backoffice/nieuw-ingredient-modal.css", html)
        self.assertIn("naamVerlaten(section, ing)", html)
        self.assertIn("naamAfrondenEnVolgende(section, ing)", html)
        self.assertIn("sideAanvullen().length", html)

    def test_ingredientenpagina_laadt_de_modal_en_toont_aanvullen(self) -> None:
        resp = self.client.get("/recipes/ingredienten/")
        html = resp.content.decode()
        self.assertIn("js/nieuw-ingredient-modal.js", html)
        # het frame van de modal (position: fixed); zonder staat hij onderaan de pagina
        self.assertIn("css/backoffice/bo-modal.css", html)
        self.assertIn("aanvullen(ing)", html)
        self.assertIn("qvOnbevestigd()", html)

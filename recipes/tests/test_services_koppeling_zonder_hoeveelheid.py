"""Een nieuw gekoppeld subrecept moet een hoeveelheid hebben (testbakkerij, 26 nov 2026).

Zonder percentage en gram rekent de engine met het hele subrecept; bij een nieuwe
koppeling gaf dat een soaker van 2 kg in een stol van 851 g. Bestaande koppelingen
zonder hoeveelheid (vangnet, demodata) blijven werken.
"""

from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError

from core.test_base import MadeFlowTestCase
from recipes.models import Recipe, RecipeComposition
from recipes.services.recipe_create import ComponentInput, IngredientInput
from recipes.services.recipe_structure_update import update_recipe_structure


class KoppelingZonderHoeveelheidTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.brood = Recipe.objects.create(
            tenant=self.tenant, name="Brood", input_mode="pct", final_weight=Decimal("800")
        )
        self.soaker = Recipe.objects.create(tenant=self.tenant, name="Soaker")

    def _opslaan(self, *componenten: ComponentInput, invoer: bool = True) -> Recipe:
        return update_recipe_structure(
            self.brood,
            self.tenant,
            name="Brood",
            input_mode="pct",
            ingredient_inputs=[
                IngredientInput("Bloem", Decimal("100"), None, "pct", True),
            ],
            component_inputs=list(componenten),
            loaded_updated_at=Recipe.objects.get(pk=self.brood.pk).updated_at,
            weiger_zonder_hoeveelheid=invoer,
        )

    def test_nieuwe_koppeling_zonder_hoeveelheid_wordt_geweigerd(self) -> None:
        with self.assertRaises(ValidationError) as ctx:
            self._opslaan(ComponentInput(child_recipe_id=self.soaker.pk))
        self.assertIn("Soaker", str(ctx.exception))
        self.assertFalse(RecipeComposition.objects.filter(parent_recipe=self.brood).exists())

    def test_nieuwe_koppeling_met_gewicht_mag(self) -> None:
        self._opslaan(ComponentInput(child_recipe_id=self.soaker.pk, amount_grams=Decimal("50")))
        self.assertEqual(self.brood.components.get().child_recipe, self.soaker)

    def test_bestaande_koppeling_zonder_hoeveelheid_blijft_werken(self) -> None:
        RecipeComposition.objects.create(parent_recipe=self.brood, child_recipe=self.soaker)
        self._opslaan(ComponentInput(child_recipe_id=self.soaker.pk))
        comp = self.brood.components.get()
        self.assertIsNone(comp.percentage)
        self.assertIsNone(comp.amount_grams)

    def test_gekoppelde_subrecepten_leest_de_huidige_koppelingen(self) -> None:
        from recipes.services.recipe_update import gekoppelde_subrecepten

        self.assertEqual(gekoppelde_subrecepten(self.brood), set())
        RecipeComposition.objects.create(parent_recipe=self.brood, child_recipe=self.soaker)
        self.assertEqual(gekoppelde_subrecepten(self.brood), {self.soaker.pk})

    def test_herstel_van_een_oude_stand_weigert_niets(self) -> None:
        """Koude blik: een oude proef of versie met zo'n koppeling bleef anders onbruikbaar."""
        self._opslaan(ComponentInput(child_recipe_id=self.soaker.pk), invoer=False)
        self.assertEqual(self.brood.components.get().child_recipe, self.soaker)


class LeegSubreceptAanmakenTests(MadeFlowTestCase):
    """ "+ Subrecept > Maak aan" maakt een recept met alleen een naam (faalde eerder met 400)."""

    def test_leeg_subrecept_mag_alleen_met_de_vlag(self) -> None:
        import json

        from django.urls import reverse

        from recipes.serializers import RecipeCreateSerializer

        self.assertFalse(RecipeCreateSerializer(data={"name": "Soaker"}).is_valid())
        self.assertTrue(
            RecipeCreateSerializer(data={"name": "Soaker", "leeg_subrecept": True}).is_valid()
        )
        antwoord = self.client.post(
            reverse("recipes:api_recipe_create"),
            json.dumps({"name": "Nieuwe soaker", "input_mode": "pct", "leeg_subrecept": True}),
            content_type="application/json",
        )
        self.assertEqual(antwoord.status_code, 201, antwoord.content)
        recept = Recipe.objects.get(pk=antwoord.json()["id"])
        self.assertEqual((recept.name, recept.tenant_id), ("Nieuwe soaker", self.tenant.pk))
        self.assertFalse(recept.recipe_ingredients.exists())

"""Elk recept-pad dat een ingredient aanmaakt vult categorie, allergenen en NEVO-voeding.

De NEVO-automaat hing alleen aan het kennisbank-endpoint; de drie recept-paden
(`recipe_create`, de herbouw en het inline-pad in `recipe_update`) maakten een kaal
ingredient aan. Deze tests pinnen vast dat alle paden via
`ingredient_crud.get_or_create_ingredient` lopen en dat een bestaand ingredient nooit
overschreven wordt.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.db import IntegrityError

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from recipes.constants import IngredientCategory
from recipes.models import Ingredient, Recipe, RecipeComposition
from recipes.nutrition_data import NUTRITION_FIELDS
from recipes.services.ingredient_crud import get_or_create_ingredient
from recipes.services.recipe_create import ComponentInput, IngredientInput, create_recipe
from recipes.services.recipe_structure_update import update_recipe_structure


def _ingredient(tenant: Tenant, name: str) -> Ingredient:
    return Ingredient.objects.get(tenant=tenant, name__iexact=name)


class RecipeCreatePathAutofillTests(MadeFlowTestCase):
    """Een nieuw recept vult voeding en allergenen voor nieuwe ingredienten."""

    def test_nieuw_ingredient_krijgt_nevo_en_allergenen(self) -> None:
        """Sesamzaad staat niet in de seed: het recept-pad maakt het aan met NEVO + allergeen."""
        create_recipe(
            tenant=self.tenant,
            name="Autofill Brood",
            ingredients=[
                IngredientInput(ingredient_name="Tarwebloem", percentage=Decimal("100")),
                IngredientInput(ingredient_name="Sesamzaad", percentage=Decimal("8")),
            ],
        )

        sesam = _ingredient(self.tenant, "Sesamzaad")
        self.assertEqual(sesam.energy_kj, Decimal("2610"))
        self.assertEqual(sesam.allergens, ["sesame"])
        self.assertEqual(sesam.category, IngredientCategory.OVERIG)

    def test_onbekende_naam_wordt_aangemaakt_zonder_voeding(self) -> None:
        """Fail-safe: geen NEVO-match betekent lege velden, geen fout."""
        create_recipe(
            tenant=self.tenant,
            name="Kruiden Brood",
            ingredients=[
                IngredientInput(ingredient_name="Tarwebloem", percentage=Decimal("100")),
                IngredientInput(ingredient_name="Bloemen/kruiden", percentage=Decimal("2")),
            ],
        )

        kruiden = _ingredient(self.tenant, "Bloemen/kruiden")
        for field in NUTRITION_FIELDS:
            self.assertIsNone(getattr(kruiden, field), field)


class RecipeUpdateRebuildPathAutofillTests(MadeFlowTestCase):
    """Het herbouw-pad van recept bewerken loopt door dezelfde helper."""

    def setUp(self) -> None:
        super().setUp()
        self.recipe = create_recipe(
            tenant=self.tenant,
            name="Bewerk Brood",
            ingredients=[IngredientInput(ingredient_name="Tarwebloem", percentage=Decimal("100"))],
        )

    def _rebuild(self, *extra: IngredientInput) -> None:
        update_recipe_structure(
            recipe=self.recipe,
            tenant=self.tenant,
            loaded_updated_at=self.recipe.updated_at,
            name=self.recipe.name,
            ingredient_inputs=[
                IngredientInput(
                    ingredient_name="Tarwebloem", percentage=Decimal("100"), is_flour=True
                ),
                *extra,
            ],
            input_mode="pct",
        )

    def test_nieuw_ingredient_bij_bewerken_krijgt_nevo_en_allergenen(self) -> None:
        self._rebuild(IngredientInput(ingredient_name="Roomboter", percentage=Decimal("5")))

        boter = _ingredient(self.tenant, "Roomboter")
        self.assertIsNotNone(boter.energy_kj)
        self.assertEqual(boter.allergens, ["milk"])

    def test_bestaand_ingredient_wordt_nooit_overschreven(self) -> None:
        """Een handmatig leeggelaten ingredient blijft leeg na bewerken."""
        water = Ingredient.objects.create(
            tenant=self.tenant, name="Water", category=IngredientCategory.VLOEISTOF
        )

        self._rebuild(IngredientInput(ingredient_name="water", percentage=Decimal("60")))

        water.refresh_from_db()
        for field in NUTRITION_FIELDS:
            self.assertIsNone(getattr(water, field), field)
        self.assertEqual(
            Ingredient.objects.filter(tenant=self.tenant, name__iexact="water").count(), 1
        )


class RecipeUpdateInlineChildPathAutofillTests(MadeFlowTestCase):
    """Het inline-pad (kind-recept bewerken op naam) loopt door dezelfde helper."""

    def setUp(self) -> None:
        super().setUp()
        self.child = create_recipe(
            tenant=self.tenant,
            name="Autofill Poolish",
            ingredients=[IngredientInput(ingredient_name="Tarwebloem", percentage=Decimal("100"))],
        )
        self.parent = Recipe.objects.create(
            tenant=self.tenant, name="Autofill Parent", input_mode="pct"
        )
        RecipeComposition.objects.create(
            parent_recipe=self.parent,
            child_recipe=self.child,
            role="voorbereiding",
            percentage=Decimal("30"),
            display_order=0,
        )

    def test_inline_nieuw_ingredient_krijgt_nevo_en_allergenen(self) -> None:
        update_recipe_structure(
            recipe=self.parent,
            tenant=self.tenant,
            loaded_updated_at=self.parent.updated_at,
            name=self.parent.name,
            ingredient_inputs=[],
            component_inputs=[
                ComponentInput(
                    child_recipe_id=self.child.id,
                    role="voorbereiding",
                    percentage=Decimal("30"),
                    display_order=0,
                )
            ],
            input_mode="pct",
            modified_child_recipes=[
                {
                    "recipe_id": self.child.id,
                    "ingredients": [
                        {"ingredient_name": "Tarwebloem", "percentage": "100", "is_flour": True},
                        {"ingredient_name": "Amandelen", "percentage": "10"},
                    ],
                }
            ],
        )

        noten = _ingredient(self.tenant, "Amandelen")
        self.assertIsNotNone(noten.energy_kj)
        self.assertEqual(noten.allergens, ["nuts"])


class GetOrCreateIngredientHelperTests(MadeFlowTestCase):
    """Directe tests op de gedeelde helper."""

    def test_case_insensitive_levert_hetzelfde_record(self) -> None:
        first, created_first = get_or_create_ingredient(self.tenant, "Water")
        second, created_second = get_or_create_ingredient(self.tenant, "water")

        self.assertTrue(created_first)
        self.assertFalse(created_second)
        self.assertEqual(first.pk, second.pk)

    def test_andere_tenant_krijgt_eigen_ingredient(self) -> None:
        """Tenant-isolatie: dezelfde naam bij tenant B vindt het record van tenant A niet."""
        other = Tenant.objects.create(name="Andere Bakkerij", slug="andere-bakkerij")
        mine, _ = get_or_create_ingredient(self.tenant, "Tarwebloem")

        theirs, created = get_or_create_ingredient(other, "Tarwebloem")

        self.assertTrue(created)
        self.assertNotEqual(mine.pk, theirs.pk)
        self.assertEqual(theirs.tenant_id, other.pk)


class GetOrCreateIngredientRaceTests(MadeFlowTestCase):
    """Een gelijktijdige aanmaak mag de recept-save niet laten klappen."""

    def test_gelijktijdige_aanmaak_hergebruikt_het_bestaande_record(self) -> None:
        """Race: het gelijktijdige verzoek won, dus de insert botst en we hergebruiken.

        Het andere verzoek zit in een eigen transactie, dus zijn record overleeft de rollback
        naar het savepoint. Dat bootsen we na door de eerste lookup leeg te laten en het record
        wel echt te laten bestaan.
        """
        gewonnen_door_de_ander = Ingredient.objects.create(
            tenant=self.tenant, name="Sesamzaad", category=IngredientCategory.OVERIG
        )
        echte_filter = Ingredient.objects.filter
        lookups = {"aantal": 0}

        def eerste_lookup_ziet_niets(*args: object, **kwargs: object) -> Any:
            lookups["aantal"] += 1
            if lookups["aantal"] == 1:
                return Ingredient.objects.none()
            return echte_filter(*args, **kwargs)

        with (
            patch.object(Ingredient.objects, "filter", side_effect=eerste_lookup_ziet_niets),
            patch.object(
                Ingredient.objects,
                "create",
                side_effect=IntegrityError("duplicate key value violates unique constraint"),
            ),
        ):
            ingredient, created = get_or_create_ingredient(self.tenant, "Sesamzaad")

        self.assertFalse(created)
        self.assertEqual(ingredient.pk, gewonnen_door_de_ander.pk)
        self.assertEqual(
            Ingredient.objects.filter(tenant=self.tenant, name__iexact="Sesamzaad").count(), 1
        )

    def test_andere_integriteitsfout_wordt_niet_stil_geslikt(self) -> None:
        """Alleen de naam-botsing is te hergebruiken; de rest hoort door te slaan."""
        with patch.object(
            Ingredient.objects, "create", side_effect=IntegrityError("iets heel anders")
        ):
            with self.assertRaises(IntegrityError):
                get_or_create_ingredient(self.tenant, "Nooit Eerder Vertoond")

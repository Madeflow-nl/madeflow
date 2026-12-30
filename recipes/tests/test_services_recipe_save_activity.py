"""Activity-log-dekking op de recept-opslagpaden (COMMIT_7).

Geverifieerd gat uit /checkplan: structuur- en productie-opslag zijn
betekenisvolle gebruikersacties maar schreven geen ActivityLog-regel
(alleen basisdeeg/loss/import logden al). Deze tests zijn de dekking:
ontbreekt de log-regel na opslag, dan faalt de test.
"""

from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError

from core.models import ActivityLog
from core.test_base import MadeFlowTestCase
from recipes.models import Recipe
from recipes.services.recipe_create import IngredientInput
from recipes.services.recipe_structure_update import update_recipe_structure
from recipes.services.recipe_update import update_recipe_production


class RecipeSaveActivityLogTests(MadeFlowTestCase):
    """Structuur- en productie-opslag schrijven elk een tenant-scoped log-regel."""

    def setUp(self) -> None:
        super().setUp()
        self.recipe = Recipe.objects.create(tenant=self.tenant, name="Log Brood", input_mode="gram")

    def test_structuur_opslag_schrijft_activity_log(self) -> None:
        update_recipe_structure(
            recipe=self.recipe,
            tenant=self.tenant,
            loaded_updated_at=self.recipe.updated_at,
            name="Log Brood",
            ingredient_inputs=[
                IngredientInput(
                    ingredient_name="Bloem Log",
                    amount_grams=Decimal("500"),
                    input_mode="gram",
                    is_flour=True,
                )
            ],
            input_mode="gram",
            actor=self.user,
        )

        entry = ActivityLog.objects.filter(
            tenant=self.tenant,
            action="recipe_structure_updated",
            target_id=self.recipe.id,
        ).first()
        self.assertIsNotNone(entry)
        assert entry is not None
        self.assertEqual(entry.actor, self.user)
        self.assertEqual(entry.target_label, "Log Brood")

    def test_productie_opslag_schrijft_activity_log(self) -> None:
        update_recipe_production(
            self.recipe,
            default_quantity=12,
            actor=self.user,
        )

        entry = ActivityLog.objects.filter(
            tenant=self.tenant,
            action="recipe_production_updated",
            target_id=self.recipe.id,
        ).first()
        self.assertIsNotNone(entry)
        assert entry is not None
        self.assertEqual(entry.actor, self.user)
        self.assertEqual(entry.changes.get("default_quantity"), "12")

    def test_zonder_actor_blijft_opslag_werken_systeem_log(self) -> None:
        # Fail-safe: callers zonder actor (bestaande paden) blijven werken.
        update_recipe_production(self.recipe, default_quantity=3)

        entry = ActivityLog.objects.filter(
            tenant=self.tenant, action="recipe_production_updated"
        ).first()
        self.assertIsNotNone(entry)
        assert entry is not None
        self.assertIsNone(entry.actor)

    def test_voorraad_velden_worden_opgeslagen(self) -> None:
        update_recipe_production(
            self.recipe, houd_voorraad=True, uitgang="verkoop", voorraad_eenheid="stuks"
        )
        self.recipe.refresh_from_db()
        self.assertTrue(self.recipe.houd_voorraad)
        self.assertEqual(self.recipe.uitgang, "verkoop")
        self.assertEqual(self.recipe.voorraad_eenheid, "stuks")

    def test_verbruik_met_stuks_wordt_fail_closed_geweigerd(self) -> None:
        # Vangnet: de invariant (Recipe.clean) weigert verbruik+stuks, ook al
        # slaat een caller de serializer-voordeur over.
        with self.assertRaises(ValidationError):
            update_recipe_production(self.recipe, uitgang="verbruik", voorraad_eenheid="stuks")

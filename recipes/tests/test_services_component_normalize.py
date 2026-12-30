"""Tests voor het gedeelde server-vangnet tegen dubbele subrecept-koppeling.

Borgt PLAN_RECEPT_EDITOR_DUBBELE_KOPPELING: een vers of bewerkt recept kan niet
meer stil een dubbele subrecept-koppeling krijgen. De normalisatie dekt create
EN beide update-paden; de IntegrityError->400 is de harde rand in de view.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

from django.db import IntegrityError

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from recipes.models import Ingredient, Recipe, RecipeComposition
from recipes.services.recipe_components_normalize import normalize_components
from recipes.services.recipe_create import (
    ComponentInput,
    IngredientInput,
    create_recipe_with_components,
)
from recipes.services.recipe_structure_update import update_recipe_structure


class NormalizeComponentsUnitTests(MadeFlowTestCase):
    """Directe tests op normalize_components()."""

    def setUp(self) -> None:
        super().setUp()
        # Moederdeeg zit genest in Zuurdesem; samen vormen ze de afstammeling-keten.
        self.moederdeeg = Recipe.objects.create(tenant=self.tenant, name="Moederdeeg")
        self.zuurdesem = Recipe.objects.create(tenant=self.tenant, name="Zuurdesem")
        RecipeComposition.objects.create(
            parent_recipe=self.zuurdesem,
            child_recipe=self.moederdeeg,
            display_order=0,
        )

    def _ci(self, child: Recipe, order: int = 0) -> ComponentInput:
        return ComponentInput(child_recipe_id=child.id, display_order=order)

    def test_root_link_naar_bestaande_afstammeling_wordt_stil_gedropt(self) -> None:
        result = normalize_components(
            [self._ci(self.zuurdesem, 0), self._ci(self.moederdeeg, 1)], self.tenant
        )
        self.assertEqual([c.child_recipe_id for c in result], [self.zuurdesem.id])

    def test_letterlijke_top_level_dubbel_wordt_gededupliceerd(self) -> None:
        result = normalize_components(
            [self._ci(self.zuurdesem, 0), self._ci(self.zuurdesem, 1)], self.tenant
        )
        self.assertEqual([c.child_recipe_id for c in result], [self.zuurdesem.id])

    def test_onafhankelijke_siblings_blijven_behouden(self) -> None:
        afwerking = Recipe.objects.create(tenant=self.tenant, name="Afwerking")
        result = normalize_components(
            [self._ci(self.zuurdesem, 0), self._ci(afwerking, 1)], self.tenant
        )
        self.assertEqual(
            sorted(c.child_recipe_id for c in result),
            sorted([self.zuurdesem.id, afwerking.id]),
        )

    def test_input_lijst_wordt_niet_gemuteerd(self) -> None:
        original = [self._ci(self.zuurdesem, 0), self._ci(self.moederdeeg, 1)]
        normalize_components(original, self.tenant)
        self.assertEqual(len(original), 2)

    def test_vreemde_tenant_child_blijft_staan_en_wordt_niet_gewalked(self) -> None:
        """Een child uit een ANDERE tenant wordt niet gedropt: normalize laat hem
        staan zodat de bestaande tenant-check hem verderop fail-closed afwijst."""
        other_tenant = Tenant.objects.create(name="Andere Bakker", slug="andere-bakker")
        vreemd = Recipe.objects.create(tenant=other_tenant, name="Vreemd Deeg")
        result = normalize_components(
            [self._ci(self.zuurdesem, 0), self._ci(vreemd, 1)], self.tenant
        )
        self.assertEqual(
            sorted(c.child_recipe_id for c in result),
            sorted([self.zuurdesem.id, vreemd.id]),
        )


class VangnetUpdatePathTests(MadeFlowTestCase):
    """Regressie op het UPDATE-pad via update_recipe_structure()."""

    def setUp(self) -> None:
        super().setUp()
        self.moederdeeg = Recipe.objects.create(tenant=self.tenant, name="Moederdeeg")
        self.zuurdesem = Recipe.objects.create(tenant=self.tenant, name="Zuurdesem")
        RecipeComposition.objects.create(
            parent_recipe=self.zuurdesem, child_recipe=self.moederdeeg, display_order=0
        )
        self.pain = Recipe.objects.create(
            tenant=self.tenant, name="Pain au levain", final_weight=Decimal("1000")
        )

    def test_fallback_payload_levert_geen_dubbele_koppeling(self) -> None:
        """De editor-fallback-payload (Moederdeeg ook als los top-level component)
        mag na opslaan GEEN root -> Moederdeeg opleveren; Moederdeeg blijft 1x."""
        update_recipe_structure(
            recipe=self.pain,
            tenant=self.tenant,
            loaded_updated_at=self.pain.updated_at,
            name="Pain au levain",
            component_inputs=[
                ComponentInput(
                    child_recipe_id=self.zuurdesem.id, display_order=0, amount_grams=Decimal("200")
                ),
                ComponentInput(
                    child_recipe_id=self.moederdeeg.id, display_order=1, amount_grams=Decimal("50")
                ),
            ],
        )
        root_children = list(
            RecipeComposition.objects.filter(parent_recipe=self.pain).values_list(
                "child_recipe_id", flat=True
            )
        )
        self.assertEqual(root_children, [self.zuurdesem.id])
        self.assertFalse(
            RecipeComposition.objects.filter(
                parent_recipe=self.pain, child_recipe=self.moederdeeg
            ).exists()
        )


class VangnetCreatePathTests(MadeFlowTestCase):
    """Regressie op het CREATE-pad via create_recipe_with_components()."""

    def setUp(self) -> None:
        super().setUp()
        self.moederdeeg = Recipe.objects.create(tenant=self.tenant, name="Moederdeeg")
        self.zuurdesem = Recipe.objects.create(tenant=self.tenant, name="Zuurdesem")
        RecipeComposition.objects.create(
            parent_recipe=self.zuurdesem, child_recipe=self.moederdeeg, display_order=0
        )

    def test_create_met_dubbele_afstammeling_dropt_de_root_link(self) -> None:
        pain = create_recipe_with_components(
            tenant=self.tenant,
            name="Pain au levain (create)",
            ingredients=[
                IngredientInput(
                    ingredient_name="Tarwebloem",
                    percentage=Decimal("100"),
                    is_flour=True,
                    display_order=0,
                ),
            ],
            components=[
                ComponentInput(child_recipe_id=self.zuurdesem.id, display_order=0),
                ComponentInput(child_recipe_id=self.moederdeeg.id, display_order=1),
            ],
        )
        root_children = list(
            RecipeComposition.objects.filter(parent_recipe=pain).values_list(
                "child_recipe_id", flat=True
            )
        )
        self.assertEqual(root_children, [self.zuurdesem.id])


class IntegrityErrorMappingTests(MadeFlowTestCase):
    """De harde rand: een (parent, child)-IntegrityError wordt 400, niet 500."""

    def setUp(self) -> None:
        super().setUp()
        # Tarwebloem bestaat als tenant-fixture; nodig voor een serializer-valide payload.
        Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Baguette",
            final_weight=Decimal("300"),
            input_mode="pct",
        )

    def test_structure_update_integrityerror_geeft_400(self) -> None:
        with patch(
            "recipes.services.recipe_structure_update.update_recipe_structure",
            side_effect=IntegrityError("duplicate key value (parent_recipe_id, child_recipe_id)"),
        ):
            response = self.client.post(
                f"/recipes/api/recipes/{self.recipe.pk}/structure-update/",
                data={
                    "name": "Baguette",
                    "loaded_updated_at": self.recipe.updated_at.isoformat(),
                    "input_mode": "pct",
                    "ingredients": [
                        {"ingredient_name": "Tarwebloem", "percentage": "100", "is_flour": True},
                    ],
                },
                content_type="application/json",
            )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("al gekoppeld", response.json()["error"])

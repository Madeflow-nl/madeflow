"""Variant maken vanaf het basisrecept (besluit productowner 7 dec 2026): nieuw recept, basisdeeg erin."""

from __future__ import annotations

import json
from decimal import Decimal

from django.urls import reverse

from core.test_base import MadeFlowTestCase
from recipes.constants import ComponentRole
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.services.variant_maken import maak_variant, variant_naam


class VariantMakenTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")
        self.noot = Ingredient.objects.create(tenant=self.tenant, name="Walnoot", category="overig")
        self.basis = Recipe.objects.create(
            tenant=self.tenant,
            name="Desembrood",
            final_weight=Decimal("800"),
            production_loss=Decimal("15"),
            bake_loss=Decimal("0"),
            default_quantity=10,
            input_mode="gram",
        )
        for i, (ing, pct, gram, meel) in enumerate(
            [(self.bloem, 100, 500, True), (self.water, 84, 420, False)]
        ):
            RecipeIngredient.objects.create(
                recipe=self.basis,
                ingredient=ing,
                percentage=Decimal(pct),
                amount_grams=Decimal(gram),
                input_mode="gram",
                is_flour=meel,
                display_order=i,
            )

    def test_nieuw_recept_met_het_basisdeeg(self) -> None:
        variant = maak_variant(self.basis, self.tenant)
        self.assertEqual(variant.name, "Desembrood variant")
        koppel = RecipeComposition.objects.get(parent_recipe=variant)
        self.assertEqual(
            (koppel.child_recipe_id, koppel.role, koppel.percentage, koppel.amount_grams),
            (self.basis.id, ComponentRole.BASISDEEG, None, None),
        )
        self.assertEqual(variant.final_weight, Decimal("800"))
        self.assertEqual(variant.default_quantity, 10)
        self.assertFalse(variant.recipe_ingredients.exists())
        # Het basisrecept blijft wat het was.
        self.assertEqual(self.basis.recipe_ingredients.count(), 2)
        self.assertFalse(RecipeComposition.objects.filter(parent_recipe=self.basis).exists())

    def test_vrije_naam(self) -> None:
        maak_variant(self.basis, self.tenant)
        self.assertEqual(variant_naam(self.basis, self.tenant), "Desembrood variant (2)")
        self.assertEqual(maak_variant(self.basis, self.tenant).name, "Desembrood variant (2)")

    def test_extra_erbij_maakt_het_stuk_zwaarder(self) -> None:
        """De bakker voert alleen zijn extra in (20% noten): basisdeeg blijft, stuk groeit."""
        variant = maak_variant(self.basis, self.tenant)
        r = self.client.post(
            reverse("recipes:api_recipe_structure_update", args=[variant.id]),
            json.dumps(
                {
                    "name": "Desembrood met noten",
                    "ingredients": [
                        {"ingredient_name": "Walnoot", "percentage": "20", "input_mode": "pct"}
                    ],
                    "components": [{"child_recipe_id": self.basis.id, "role": "basisdeeg"}],
                    "input_mode": "gram",
                    "loaded_updated_at": variant.updated_at.isoformat(),
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 200, r.content)
        variant.refresh_from_db()
        self.assertEqual(variant.name, "Desembrood met noten")
        # 920 g deeg per stuk (800 x 1,15) waarvan 500 g bloem; 100 g noten erbij = 1.020 g.
        self.assertAlmostEqual(float(variant.final_weight or 0) * 1.15, 1020, delta=0.5)

    def test_api(self) -> None:
        r = self.client.post(reverse("recipes:api_recipe_variant_maken", args=[self.basis.id]))
        self.assertEqual(r.status_code, 200, r.content)
        data = r.json()
        self.assertEqual(data["name"], "Desembrood variant")
        self.assertTrue(data["redirect_url"].endswith(f"/{data['id']}/?variant=nieuw"))
        r = self.client.post(reverse("recipes:api_recipe_variant_maken", args=[999999]))
        self.assertEqual(r.status_code, 404)

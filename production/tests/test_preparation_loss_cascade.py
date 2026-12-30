"""Integratie: het bereidingsoverzicht past het tenant-default-verlies toe.

C2 (verlies-cascade): een recept zonder eigen verlies-instelling rekende in
``build_preparation_context`` met 0% verlies. Nu volgt het de bakkerij-standaard
via ``resolve_recipe_loss``, zodat de berekende deeg-grammen meeschalen met het
ingestelde productieverlies.
"""

from __future__ import annotations

from decimal import Decimal

from production.services.preparation import build_preparation_context
from recipes.models import Recipe

from ._base import PreparationTestBase


class PreparationLossCascadeTests(PreparationTestBase):
    def _roggedesem(self) -> Recipe:
        desem = Recipe.objects.create(
            tenant=self.tenant,
            name="Roggedesem-cascade",
            final_weight=Decimal("200"),
            is_active=True,
        )
        from recipes.models import RecipeIngredient

        RecipeIngredient.objects.create(
            recipe=desem,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=desem,
            ingredient=self.water,
            percentage=Decimal("80"),
            is_flour=False,
            display_order=1,
        )
        return desem

    def _section_grams(self, recipe: Recipe) -> Decimal:
        """Bouw de bereidingscontext en som de grammen van de roggedesem-sectie."""
        product = self._make_product(name=f"Product-{recipe.name}", recipe=recipe)
        ctx = self._make_ctx([(product, 10)])
        result = build_preparation_context(ctx, self.date_from, self.date_to, self.tenant.name)
        section = next(s for s in result.preparation_sections if s.label == "Roggedesem-cascade")
        comp = section.components[0]
        assert comp is not None
        return sum((ing.grams for ing in comp.ingredients), Decimal("0"))

    def test_tenant_default_verlies_schaalt_de_grammen(self) -> None:
        # Bakkerij-standaard: 20% productieverlies, 0% bakverlies -> loss_factor 1 / 0,8 = 1,25.
        self.tenant.default_production_loss = Decimal("20.0")
        self.tenant.default_bake_loss = Decimal("0.0")
        self.tenant.save(update_fields=["default_production_loss", "default_bake_loss"])

        desem = self._roggedesem()

        # Recept zonder override volgt de standaard (20% verlies).
        brood_default = self._make_composed_recipe("Brood-default", desem, "voorbereiding")
        grams_default = self._section_grams(brood_default)

        # Hetzelfde recept met een expliciete 0%-override = de oude (foute) 0-uitkomst.
        brood_zero = self._make_composed_recipe("Brood-zero", desem, "voorbereiding")
        brood_zero.production_loss = Decimal("0")
        brood_zero.bake_loss = Decimal("0")
        brood_zero.save(update_fields=["production_loss", "bake_loss"])
        grams_zero = self._section_grams(brood_zero)

        # Bewijs: de standaard telt mee (niet 0) en schaalt met factor 1 / (1 - 0,20).
        self.assertGreater(grams_default, grams_zero)
        self.assertAlmostEqual(float(grams_default / grams_zero), 1 / (1 - 0.20), places=2)

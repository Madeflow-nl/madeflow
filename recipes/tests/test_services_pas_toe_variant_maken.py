"""Variant maken en ontkoppelen via ``pas_toe`` (COMMIT_R13a deel 2): een nieuwe variant weegt
precies het basisrecept af (zelfde batch); ontkoppelen weegt hetzelfde af. Verzonnen recepten."""

from __future__ import annotations

from dataclasses import replace

from recipes.constants import ComponentRole, Rekenwijze
from recipes.models import Recipe, RecipeComposition
from recipes.services.calc.pas_toe.lezen import vorm_van
from recipes.services.recipe_basisdeeg import convert_to_variant, ontkoppel_basisdeeg
from recipes.services.variant_maken import maak_variant
from recipes.tests.test_services_pas_toe_koppelen import _Deeg


class VariantMakenEnOntkoppelenTests(_Deeg):
    def test_variant_weegt_het_basisrecept_af(self) -> None:
        variant = maak_variant(self.wit, self.tenant)
        self.assertEqual(variant.batch_g, self.wit.batch_g)
        self.assertEqual(self._gram_per_ingredient(variant), self._gram_per_ingredient(self.wit))
        self.assertIsNotNone(vorm_van(variant).basisdeeg)

    def test_variant_van_een_bron_per_batch_is_per_stuk(self) -> None:
        Recipe.objects.filter(pk=self.wit.pk).update(batch_invoer=True)
        self.wit.refresh_from_db()
        self.assertFalse(maak_variant(self.wit, self.tenant).batch_invoer)

    def test_ontkoppelen_weegt_hetzelfde_af(self) -> None:
        convert_to_variant(recipe=self.krent, source_recipe=self.wit)
        self.krent.refresh_from_db()
        voor = self._gram_per_ingredient(self.krent)
        ontkoppel_basisdeeg(recipe=self.krent)
        self.krent.refresh_from_db()
        self.assertEqual(self._gram_per_ingredient(self.krent), voor)
        self.assertFalse(
            RecipeComposition.objects.filter(
                parent_recipe=self.krent, role=ComponentRole.BASISDEEG
            ).exists()
        )

    def test_rondgang_vorm(self) -> None:
        convert_to_variant(recipe=self.krent, source_recipe=self.wit)
        self.krent.refresh_from_db()
        vorm = vorm_van(self.krent)
        self.assertEqual(replace(vorm, basisdeeg=None).rekenwijze, Rekenwijze.PCT)
        self.assertEqual(len(vorm.koppels), 1)

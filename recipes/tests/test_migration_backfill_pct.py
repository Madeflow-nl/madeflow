"""Tests voor de 0031_backfill_component_pct data-migratie.

Bestaande recepten in de pct/gram-mix-staat (pct-root + gram-only-onderdeel/
ingredient met bloem-basis) krijgen het afgeleide percentage, zodat ook
al-opgeslagen recepten correct rekenen (som van component-totalen == deeggewicht).

Dekt: afleiding + som-invariant, idempotentie, bloem-loos overslaan (fail-closed),
en een niet-gemengd (puur-gram) recept dat ongemoeid blijft. De forward-functie
wordt direct tegen de live model-registry aangeroepen (geen migration-executor-lib
in de repo). Zie docs/plans/PLAN_RECEPT_CALC_PCT_GRAM_FIX.md (C2).
"""

from __future__ import annotations

from decimal import Decimal
from importlib import import_module

from django.apps import apps as global_apps

from core.test_base import MadeFlowTestCase
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.tests.stuk_van_het_recept import per_stuk

_migration = import_module("recipes.migrations.0031_backfill_component_pct")
backfill_component_pct = _migration.backfill_component_pct

_CENT = Decimal("0.01")


class BackfillComponentPctTests(MadeFlowTestCase):
    def _run(self) -> None:
        backfill_component_pct(global_apps, None)

    def _ingredient(self, name: str, category: str = "bloem") -> Ingredient:
        ing, _ = Ingredient.objects.get_or_create(
            tenant=self.tenant, name=name, defaults={"category": category}
        )
        return ing

    def _gram_only_child(self) -> Recipe:
        """Gram-only kind-recept (Soaker) zonder eigen bloem."""
        child = Recipe.objects.create(
            tenant=self.tenant,
            name="BF Soaker",
            final_weight=Decimal("500"),
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )
        RecipeIngredient.objects.create(
            recipe=child,
            ingredient=self._ingredient("BF Zaad", category="overig"),
            percentage=None,
            amount_grams=Decimal("500"),
            is_flour=False,
        )
        return child

    def _mixed_parent(self, child: Recipe) -> tuple[Recipe, RecipeComposition]:
        """Pct-root (bloem 100% + 1000g, water 60% + 600g) met een gram-only
        onderdeel (percentage None, 500g) - de buggy mix-staat."""
        parent = Recipe.objects.create(
            tenant=self.tenant,
            name="BF Brood",
            final_weight=Decimal("1500"),
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )
        RecipeIngredient.objects.create(
            recipe=parent,
            ingredient=self._ingredient("BF Bloem"),
            percentage=Decimal("100"),
            amount_grams=Decimal("1000"),
            is_flour=True,
        )
        RecipeIngredient.objects.create(
            recipe=parent,
            ingredient=self._ingredient("BF Water", category="vloeistof"),
            percentage=Decimal("60"),
            amount_grams=Decimal("600"),
            is_flour=False,
        )
        comp = RecipeComposition.objects.create(
            parent_recipe=parent,
            child_recipe=child,
            percentage=None,
            amount_grams=Decimal("500"),
        )
        return parent, comp

    def test_backfill_zet_percentage_en_som_is_deeggewicht(self) -> None:
        """Het gram-only onderdeel krijgt een percentage (500/1000*100=50%) en de
        engine sommeert de component-totalen cent-exact op het deeggewicht."""
        child = self._gram_only_child()
        parent, comp = self._mixed_parent(child)

        self._run()

        comp.refresh_from_db()
        self.assertEqual(comp.percentage, Decimal("50.00"))

        result = per_stuk(parent, quantity=1)
        total = sum((ir.grams for c in result.components for ir in c.ingredients), Decimal("0"))
        self.assertEqual(
            total.quantize(_CENT),
            result.total_dough_weight.quantize(_CENT),
            "som van component-totalen wijkt af van het deeggewicht na backfill",
        )

    def test_backfill_is_idempotent(self) -> None:
        """Tweede run verandert niets (geen dubbele/verschoven percentages)."""
        child = self._gram_only_child()
        parent, comp = self._mixed_parent(child)

        self._run()
        comp.refresh_from_db()
        first = comp.percentage

        self._run()
        comp.refresh_from_db()
        self.assertEqual(comp.percentage, first)
        self.assertEqual(comp.percentage, Decimal("50.00"))

    def test_bloemloos_recept_wordt_overgeslagen(self) -> None:
        """Fail-closed: zonder bloem-basis wordt geen percentage geraden, geen crash."""
        child = self._gram_only_child()
        parent = Recipe.objects.create(
            tenant=self.tenant,
            name="BF Bloemloos",
            final_weight=Decimal("1100"),
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )
        # Water mét percentage -> recept is pct-modus, maar er is geen bloem-basis.
        RecipeIngredient.objects.create(
            recipe=parent,
            ingredient=self._ingredient("BF Water2", category="vloeistof"),
            percentage=Decimal("60"),
            amount_grams=Decimal("600"),
            is_flour=False,
        )
        comp = RecipeComposition.objects.create(
            parent_recipe=parent,
            child_recipe=child,
            percentage=None,
            amount_grams=Decimal("500"),
        )

        self._run()

        comp.refresh_from_db()
        self.assertIsNone(comp.percentage, "zonder bloem-basis mag niets geraden worden")

    def test_puur_gram_recept_blijft_ongemoeid(self) -> None:
        """Een niet-gemengd (puur-gram, total_pct=0) recept wordt niet aangeraakt:
        het rekent al correct gram-proportioneel en mag niet naar pct-modus flippen."""
        child = self._gram_only_child()
        parent = Recipe.objects.create(
            tenant=self.tenant,
            name="BF PuurGram",
            final_weight=Decimal("1500"),
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )
        # Alles gram-only: geen enkel percentage -> total_pct = 0.
        RecipeIngredient.objects.create(
            recipe=parent,
            ingredient=self._ingredient("BF Bloem3"),
            percentage=None,
            amount_grams=Decimal("1000"),
            is_flour=True,
        )
        comp = RecipeComposition.objects.create(
            parent_recipe=parent,
            child_recipe=child,
            percentage=None,
            amount_grams=Decimal("500"),
        )
        flour = RecipeIngredient.objects.get(recipe=parent, ingredient__name="BF Bloem3")

        self._run()

        comp.refresh_from_db()
        flour.refresh_from_db()
        self.assertIsNone(comp.percentage, "puur-gram onderdeel mag niet geraden worden")
        self.assertIsNone(flour.percentage, "puur-gram ingredient mag niet geraden worden")

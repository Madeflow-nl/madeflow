"""Service-tests: pct/gram-mix krijgt altijd een percentage bij OPSLAAN (C1).

Achtergrond
-----------
De rekenmotor werkt in pct-modus met een afgeleid bloem-anker. Een onderdeel of
ingredient dat alleen in grammen is opgeslagen (geen percentage) wordt dan ofwel
rauw (ongeschaald) meegenomen (component) ofwel stil overgeslagen (ingredient).
Create leidt het percentage al af uit de grammen; het update/recreate-pad deed
dat NIET en maakte zo bij elke edit de gemengde staat opnieuw.

Deze tests pinnen de regel vast: na ``update_recipe_structure`` (het vervangpad ``update_recipe`` is weg sinds R6h)
heeft elk gram-onderdeel en gram-ingredient in een recept met bloem-basis een
percentage, en sommeert de engine in pct-modus op het deeggewicht. Fail-closed:
een bloem-loos recept raadt geen percentage (en crasht niet).

Zie ``docs/plans/PLAN_RECEPT_CALC_PCT_GRAM_FIX.md`` (C1).
"""

from __future__ import annotations

from decimal import Decimal

from django.test import SimpleTestCase

from core.test_base import MadeFlowTestCase
from recipes.models import Recipe, RecipeComposition
from recipes.services.recipe_components_normalize import apply_derived_percentages
from recipes.services.recipe_create import (
    ComponentInput,
    IngredientInput,
    create_recipe,
    create_recipe_with_components,
)
from recipes.services.recipe_structure_update import update_recipe_structure
from recipes.tests.stuk_van_het_recept import per_stuk

_CENT = Decimal("0.01")


class ApplyDerivedPercentagesUnitTests(SimpleTestCase):
    """Directe unit-tests op de gedeelde derive-helper (geen DB nodig)."""

    def test_leidt_percentage_af_uit_grammen(self) -> None:
        """Item met grammen maar zonder percentage krijgt grams/flour*100."""
        item = ComponentInput(child_recipe_id=1, amount_grams=Decimal("250"))
        apply_derived_percentages([item], Decimal("1000"))
        self.assertEqual(item.percentage, Decimal("25.00"))

    def test_laat_bestaand_percentage_ongemoeid(self) -> None:
        """Een item dat al een percentage heeft, wordt niet overschreven."""
        item = ComponentInput(
            child_recipe_id=1, amount_grams=Decimal("250"), percentage=Decimal("40")
        )
        apply_derived_percentages([item], Decimal("1000"))
        self.assertEqual(item.percentage, Decimal("40"))

    def test_zonder_bloembasis_raadt_niets_fail_closed(self) -> None:
        """Geen bloem-basis (0/None) -> percentage blijft None (fail-closed)."""
        for basis in (Decimal("0"), None):
            item = ComponentInput(child_recipe_id=1, amount_grams=Decimal("250"))
            apply_derived_percentages([item], basis)
            self.assertIsNone(item.percentage)

    def test_item_zonder_grammen_blijft_none(self) -> None:
        """Een pct-only item (geen grammen) wordt niet aangeraakt."""
        item = ComponentInput(child_recipe_id=1, amount_grams=None)
        apply_derived_percentages([item], Decimal("1000"))
        self.assertIsNone(item.percentage)


class PctGramDeriveOnUpdateTests(MadeFlowTestCase):
    """Na opslaan via het update-pad krijgt elk gram-onderdeel/ingredient in een
    recept met bloem-basis een afgeleid percentage, zodat de engine meeschaalt."""

    def _make_soaker_child(self) -> int:
        """Een gram-only kind-recept (Soaker) zonder eigen bloem; retourneert id."""
        child = create_recipe(
            tenant=self.tenant,
            name="PG Soaker",
            final_weight=Decimal("500"),
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
            ingredients=[
                IngredientInput(
                    ingredient_name="PG Zaad",
                    amount_grams=Decimal("500"),
                    is_flour=False,
                ),
            ],
        )
        return child.id

    def _make_parent_with_component(self, child_id: int) -> Recipe:
        """Bouw een parent (bloem 1000g + water 600g) met een gram-onderdeel 500g."""
        return create_recipe_with_components(
            tenant=self.tenant,
            name="PG Brood",
            final_weight=Decimal("1500"),
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
            ingredients=[
                IngredientInput(
                    ingredient_name="PG Bloem", amount_grams=Decimal("1000"), is_flour=True
                ),
                IngredientInput(
                    ingredient_name="PG Water", amount_grams=Decimal("600"), is_flour=False
                ),
            ],
            components=[
                ComponentInput(child_recipe_id=child_id, amount_grams=Decimal("500")),
            ],
        )

    def test_update_via_structure_pad_dekt_dezelfde_afleiding(self) -> None:
        """De gedeelde recreate-laag dekt ook update_recipe_structure (sheet-pad)."""
        child_id = self._make_soaker_child()
        parent = self._make_parent_with_component(child_id)

        update_recipe_structure(
            parent,
            self.tenant,
            loaded_updated_at=parent.updated_at,
            name="PG Brood",
            ingredient_inputs=[
                IngredientInput(
                    ingredient_name="PG Bloem", amount_grams=Decimal("1000"), is_flour=True
                ),
                IngredientInput(
                    ingredient_name="PG Water", amount_grams=Decimal("600"), is_flour=False
                ),
            ],
            component_inputs=[
                ComponentInput(child_recipe_id=child_id, amount_grams=Decimal("500")),
            ],
        )

        comp = RecipeComposition.objects.get(parent_recipe=parent, child_recipe_id=child_id)
        # Sinds R11a bewaart het aangemaakte recept geen gram: het typen naar rato op een meelbasis
        # van 1500 / 2,1 g rondt op 0,0001 % af (vondst R11a, README "Beslissingen").
        assert comp.percentage is not None
        self.assertAlmostEqual(comp.percentage, Decimal("50.00"), delta=Decimal("0.001"))

    def test_bloemloos_recept_raadt_geen_percentage_fail_closed(self) -> None:
        """Fail-closed: zonder bloem-basis wordt geen percentage geraden en crasht
        de save/berekening niet (de engine signaleert dit later, C3)."""
        child_id = self._make_soaker_child()
        parent = create_recipe_with_components(
            tenant=self.tenant,
            name="PG Bloemloos",
            final_weight=Decimal("1100"),
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
            ingredients=[
                IngredientInput(
                    ingredient_name="PG Water3", amount_grams=Decimal("600"), is_flour=False
                ),
            ],
            components=[
                ComponentInput(child_recipe_id=child_id, amount_grams=Decimal("500")),
            ],
        )

        update_recipe_structure(
            parent,
            self.tenant,
            loaded_updated_at=parent.updated_at,
            name="PG Bloemloos",
            ingredient_inputs=[
                IngredientInput(
                    ingredient_name="PG Water3", amount_grams=Decimal("600"), is_flour=False
                ),
            ],
            component_inputs=[
                ComponentInput(child_recipe_id=child_id, amount_grams=Decimal("500")),
            ],
        )

        comp = RecipeComposition.objects.get(parent_recipe=parent, child_recipe_id=child_id)
        self.assertIsNone(
            comp.percentage,
            "zonder bloem-basis mag geen percentage geraden worden (fail-closed)",
        )
        # Geen crash bij berekenen (gram-proportioneel pad).
        result = per_stuk(parent, quantity=1)
        self.assertGreater(float(result.total_dough_weight), 0.0)

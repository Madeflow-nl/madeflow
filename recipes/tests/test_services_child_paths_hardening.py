"""Tests voor de fail-closed hardening van de child-paden (COMMIT_6B).

Twee gaten uit de vault (code-review 2026-06-14), allebei onder de paden
waar het recept-detail-scherm sinds COMMIT_6 op leunt:
- `check-descendants-geen-cyclus-bescherming`: een al-bestaande cyclus in de
  DB liet `_check_descendants` oneindig recursen (RecursionError -> 500).
- `update-modified-children-mist-bloem-invariant`: het update-pad herbouwde
  kind-ingredienten zonder de bloem=100%-check die create wel afdwingt.
"""

from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError

from core.test_base import MadeFlowTestCase
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.services.recipe_create import (
    CircularReferenceError,
    ComponentInput,
    validate_no_circular_ref,
)
from recipes.services.recipe_structure_update import update_recipe_structure


class CyclusWalkerTests(MadeFlowTestCase):
    """_check_descendants termineert altijd, ook op kapotte legacy-data."""

    def setUp(self) -> None:
        super().setUp()
        self.a = self._recipe("Cyclus A")
        self.b = self._recipe("Cyclus B")
        self.x = self._recipe("Cyclus X")

    def _recipe(self, name: str) -> Recipe:
        return Recipe.objects.create(tenant=self.tenant, name=name, input_mode="gram")

    def _link(self, parent: Recipe, child: Recipe) -> None:
        # Direct via de ORM: bewust LANGS de validaties (zoals legacy-data).
        RecipeComposition.objects.create(
            parent_recipe=parent,
            child_recipe=child,
            role="voorbereiding",
            display_order=0,
        )

    def test_bestaande_cyclus_geeft_nette_fout_geen_recursionerror(self) -> None:
        self._link(self.a, self.b)
        self._link(self.b, self.a)  # bestaande cyclus, buiten de validaties om

        with self.assertRaises(CircularReferenceError):
            validate_no_circular_ref(self.x.id, self.a.id, self.tenant)

    def test_diamant_gedeeld_subrecept_is_geen_cyclus(self) -> None:
        # A -> B -> D en A -> C -> D: D twee keer in de boom, geen cyclus.
        c = self._recipe("Cyclus C")
        d = self._recipe("Cyclus D")
        self._link(self.a, self.b)
        self._link(self.a, c)
        self._link(self.b, d)
        self._link(c, d)

        # Mag gewoon slagen: X zit nergens in de boom van A.
        validate_no_circular_ref(self.x.id, self.a.id, self.tenant)

    def test_te_diepe_legacy_keten_stopt_op_de_diepte_grens(self) -> None:
        # Keten dieper dan MAX_NESTING_DEPTH, direct via de ORM aangelegd.
        chain = [self._recipe(f"Keten {i}") for i in range(8)]
        for parent, child in zip(chain, chain[1:], strict=False):
            self._link(parent, child)

        with self.assertRaises(CircularReferenceError):
            validate_no_circular_ref(self.x.id, chain[0].id, self.tenant)

    def test_target_in_boom_blijft_geweigerd(self) -> None:
        # Bestaand gedrag: A koppelen onder X terwijl X al in de boom van A zit.
        self._link(self.a, self.x)

        with self.assertRaises(CircularReferenceError):
            validate_no_circular_ref(self.x.id, self.a.id, self.tenant)


class UpdateModifiedChildrenBloemInvariantTests(MadeFlowTestCase):
    """Het update-pad dwingt dezelfde bloem=100%-invariant af als create."""

    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.create(tenant=self.tenant, name="Bloem H", category="meel")
        self.water = Ingredient.objects.create(
            tenant=self.tenant, name="Water H", category="vloeistof"
        )

        self.child = Recipe.objects.create(tenant=self.tenant, name="H Voordeeg", input_mode="pct")
        RecipeIngredient.objects.create(
            recipe=self.child,
            ingredient=self.bloem,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )
        self.parent = Recipe.objects.create(tenant=self.tenant, name="H Brood", input_mode="pct")
        RecipeComposition.objects.create(
            parent_recipe=self.parent,
            child_recipe=self.child,
            role="voorbereiding",
            percentage=Decimal("30"),
            display_order=0,
        )

    def _update_with_child(self, ingredients: list[dict[str, object]]) -> None:
        # Zoals de echte client: components mee (de structuur wordt eerst
        # herbouwd), plus de gewijzigde kind-inhoud.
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
            modified_child_recipes=[{"recipe_id": self.child.id, "ingredients": ingredients}],
        )

    def test_bloem_200_procent_in_pct_kind_wordt_geweigerd(self) -> None:
        # Was: stil geaccepteerd; nu dezelfde fout als create.
        with self.assertRaises(ValidationError) as ctx:
            self._update_with_child(
                [
                    {"ingredient_id": self.bloem.id, "percentage": "100", "is_flour": True},
                    {"ingredient_id": self.water.id, "percentage": "100", "is_flour": True},
                ]
            )
        self.assertIn("Bloem-percentages", str(ctx.exception))
        # Fail-closed: de oude kind-inhoud staat er nog (check voor de delete).
        self.assertEqual(self.child.recipe_ingredients.count(), 1)

    def test_bloem_100_procent_wordt_gewoon_herbouwd(self) -> None:
        self._update_with_child(
            [
                {"ingredient_id": self.bloem.id, "percentage": "100", "is_flour": True},
                {"ingredient_id": self.water.id, "percentage": "65", "is_flour": False},
            ]
        )

        names = set(self.child.recipe_ingredients.values_list("ingredient__name", flat=True))
        self.assertEqual(names, {"Bloem H", "Water H"})

    def test_gram_kind_zonder_pct_blijft_toegestaan(self) -> None:
        # Gram-mode kind: geen pct-rijen, de invariant slaat niet aan (zoals create).
        self.child.input_mode = "gram"
        self.child.save()

        self._update_with_child(
            [
                {"ingredient_id": self.bloem.id, "amount_grams": "500", "is_flour": True},
                {"ingredient_id": self.water.id, "amount_grams": "300", "is_flour": False},
            ]
        )

        self.assertEqual(self.child.recipe_ingredients.count(), 2)


class ChildUpdatedAtBumpTests(UpdateModifiedChildrenBloemInvariantTests):
    """Stale-guard-consistentie: een kind-edit bumpt het kind zijn updated_at.

    Zonder de bump zou het eigen detail-scherm van het kind een parent-scherm-
    edit niet detecteren en stil overschrijven (koude blik merge-ronde).
    """

    def test_child_edit_bumpt_updated_at_van_het_kind(self) -> None:
        before = self.child.updated_at

        self._update_with_child(
            [
                {"ingredient_id": self.bloem.id, "percentage": "100", "is_flour": True},
                {"ingredient_id": self.water.id, "percentage": "65", "is_flour": False},
            ]
        )

        self.child.refresh_from_db()
        self.assertGreater(self.child.updated_at, before)

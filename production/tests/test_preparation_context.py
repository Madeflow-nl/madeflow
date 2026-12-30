"""Tests voor production.services.preparation.build_preparation_context.

Cluster: context-builder gedrag (voorbereiding/afwerking secties,
edge-cases zoals product zonder recept of zonder bestellingen,
nesting/sortering en gedeelde sub-recepten).

PDF-render gedrag staat in test_preparation.py (legacy renderer,
verdwijnt in Tier 3.3.2). View-endpoint tests staan in
test_bereiding_v2_view.py.
"""

from __future__ import annotations

from decimal import Decimal

from production.services.preparation import build_preparation_context
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient

from ._base import PreparationTestBase


class VoorbereidingComponentTests(PreparationTestBase):
    """a) Voorbereiding component appears in preparation_sections."""

    def test_voorbereiding_component(self) -> None:
        """Recept met roggedesem (role=voorbereiding) → in preparation_sections."""
        roggedesem = Recipe.objects.create(
            tenant=self.tenant,
            name="Roggedesem-voorb",
            final_weight=Decimal("200"),
            is_active=True,
            prep_time_hours=12,
        )
        RecipeIngredient.objects.create(
            recipe=roggedesem,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=roggedesem,
            ingredient=self.water,
            percentage=Decimal("80"),
            is_flour=False,
            display_order=1,
        )

        brood = self._make_composed_recipe("Roggebrood-voorb", roggedesem, "voorbereiding")
        product = self._make_product(name="Roggebrood-voorb", recipe=brood)
        ctx = self._make_ctx([(product, 10)])

        result = build_preparation_context(ctx, self.date_from, self.date_to, self.tenant.name)

        prep_labels = [s.label for s in result.preparation_sections]
        self.assertIn("Roggedesem-voorb", prep_labels)

        section = next(s for s in result.preparation_sections if s.label == "Roggedesem-voorb")
        self.assertEqual(section.prep_notes, "12u")
        self.assertIsNotNone(section.components[0])


class AfwerkingMetPrepTimeTests(PreparationTestBase):
    """b) Afwerking met prep_time appears in both pages."""

    def test_afwerking_met_prep_time(self) -> None:
        """Afwerking met prep_time_hours → preparation_sections EN production_sections."""
        soaker = Recipe.objects.create(
            tenant=self.tenant,
            name="Soaker",
            final_weight=Decimal("100"),
            is_active=True,
            prep_time_hours=8,
        )
        RecipeIngredient.objects.create(
            recipe=soaker,
            ingredient=self.water,
            percentage=Decimal("100"),
            is_flour=False,
            display_order=0,
        )

        brood = self._make_composed_recipe("Soakerbrood", soaker, "afwerking", Decimal("10"))
        product = self._make_product(name="Soakerbrood", recipe=brood)
        ctx = self._make_ctx([(product, 10)])

        result = build_preparation_context(ctx, self.date_from, self.date_to, self.tenant.name)

        prep_labels = [s.label for s in result.preparation_sections]
        prod_labels = [s.label for s in result.production_sections]
        self.assertIn("Soaker", prep_labels)
        self.assertIn("Soaker", prod_labels)

        section = next(s for s in result.preparation_sections if s.label == "Soaker")
        self.assertEqual(section.prep_notes, "8u")


class AfwerkingZonderPrepTimeTests(PreparationTestBase):
    """c) Afwerking zonder prep_time appears only in production."""

    def test_afwerking_zonder_prep_time(self) -> None:
        """Afwerking zonder prep_time → alleen in production_sections."""
        ei_wash = Recipe.objects.create(
            tenant=self.tenant,
            name="Ei-wash",
            final_weight=Decimal("50"),
            is_active=True,
            prep_time_hours=None,
        )
        ei, _ = Ingredient.objects.get_or_create(
            tenant=self.tenant, name="Ei", defaults={"category": "overig"}
        )
        RecipeIngredient.objects.create(
            recipe=ei_wash,
            ingredient=ei,
            percentage=Decimal("100"),
            is_flour=False,
            display_order=0,
        )

        brood = self._make_composed_recipe("Eibrood", ei_wash, "afwerking", Decimal("5"))
        product = self._make_product(name="Eibrood", recipe=brood)
        ctx = self._make_ctx([(product, 10)])

        result = build_preparation_context(ctx, self.date_from, self.date_to, self.tenant.name)

        prep_labels = [s.label for s in result.preparation_sections]
        prod_labels = [s.label for s in result.production_sections]
        self.assertNotIn("Ei-wash", prep_labels)
        self.assertIn("Ei-wash", prod_labels)


class ProductZonderReceptTests(PreparationTestBase):
    """d) Product zonder recept wordt overgeslagen."""

    def test_product_zonder_recept(self) -> None:
        """Product zonder recipe FK wordt overgeslagen (geen crash)."""
        product = self._make_product(name="Zonder recept", recipe=None)
        ctx = self._make_ctx([(product, 10)])

        result = build_preparation_context(ctx, self.date_from, self.date_to, self.tenant.name)

        self.assertEqual(len(result.products), 0)
        self.assertEqual(len(result.preparation_sections), 0)
        self.assertEqual(len(result.production_sections), 0)


class ProductMetNulBestellingenTests(PreparationTestBase):
    """e) Product met nul bestellingen wordt overgeslagen."""

    def test_product_met_nul_bestellingen(self) -> None:
        """Product met grand_total=0 staat niet in products lijst."""
        recipe = self._make_simple_recipe()
        product = self._make_product(recipe=recipe)
        ctx = self._make_ctx([(product, 0)])

        result = build_preparation_context(ctx, self.date_from, self.date_to, self.tenant.name)

        self.assertEqual(len(result.products), 0)


class MeerdereProductenZelfdeComponentTests(PreparationTestBase):
    """f) Meerdere producten met dezelfde component."""

    def test_meerdere_producten_zelfde_component(self) -> None:
        """Twee producten met dezelfde roggedesem → sectie bevat beide producten."""
        roggedesem = Recipe.objects.create(
            tenant=self.tenant,
            name="Roggedesem-multi",
            final_weight=Decimal("200"),
            is_active=True,
            prep_time_hours=12,
        )
        RecipeIngredient.objects.create(
            recipe=roggedesem,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=roggedesem,
            ingredient=self.water,
            percentage=Decimal("80"),
            is_flour=False,
            display_order=1,
        )

        brood_a = self._make_composed_recipe("Brood A-multi", roggedesem, "voorbereiding")
        brood_b = self._make_composed_recipe("Brood B-multi", roggedesem, "voorbereiding")

        product_a = self._make_product(name="Product A-multi", recipe=brood_a)
        product_b = self._make_product(name="Product B-multi", recipe=brood_b)
        ctx = self._make_ctx([(product_a, 10), (product_b, 5)])

        result = build_preparation_context(ctx, self.date_from, self.date_to, self.tenant.name)

        self.assertEqual(len(result.products), 2)

        section = next(s for s in result.preparation_sections if s.label == "Roggedesem-multi")
        # Both products should have a ComponentResult
        self.assertIsNotNone(section.components[0])
        self.assertIsNotNone(section.components[1])

        # Product A (qty=10) should have roughly double the grams of Product B (qty=5)
        comp_a = section.components[0]
        comp_b = section.components[1]
        assert comp_a is not None
        assert comp_b is not None
        grams_a = sum(ing.grams for ing in comp_a.ingredients)
        grams_b = sum(ing.grams for ing in comp_b.ingredients)
        self.assertGreater(grams_a, grams_b)
        self.assertAlmostEqual(float(grams_a / grams_b), 2.0, places=1)


class DrielaagNestingTests(PreparationTestBase):
    """g+h) Drielaags recept: nesting, sortering en referentie-rij logica."""

    def setUp(self) -> None:
        super().setUp()
        # Desemstarter (leaf, prep_time=24)
        self.desemstarter = Recipe.objects.create(
            tenant=self.tenant,
            name="Desemstarter-nest",
            final_weight=Decimal("100"),
            is_active=True,
            prep_time_hours=24,
        )
        RecipeIngredient.objects.create(
            recipe=self.desemstarter,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.desemstarter,
            ingredient=self.water,
            percentage=Decimal("100"),
            is_flour=False,
            display_order=1,
        )

        # Voordeeg (intermediate, prep_time=16) -> Desemstarter
        self.voordeeg = Recipe.objects.create(
            tenant=self.tenant,
            name="Voordeeg-nest",
            final_weight=Decimal("500"),
            is_active=True,
            prep_time_hours=16,
        )
        RecipeIngredient.objects.create(
            recipe=self.voordeeg,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.voordeeg,
            ingredient=self.water,
            percentage=Decimal("100"),
            is_flour=False,
            display_order=1,
        )
        RecipeComposition.objects.create(
            parent_recipe=self.voordeeg,
            child_recipe=self.desemstarter,
            role="voorbereiding",
            percentage=Decimal("20"),
            display_order=0,
        )

        # Hoofdrecept (root) -> Voordeeg
        self.hoofdrecept = Recipe.objects.create(
            tenant=self.tenant,
            name="Drielaags-nest",
            final_weight=Decimal("1000"),
            is_active=True,
        )
        RecipeIngredient.objects.create(
            recipe=self.hoofdrecept,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.hoofdrecept,
            ingredient=self.water,
            percentage=Decimal("60"),
            is_flour=False,
            display_order=1,
        )
        RecipeIngredient.objects.create(
            recipe=self.hoofdrecept,
            ingredient=self.zout,
            percentage=Decimal("2"),
            is_flour=False,
            display_order=2,
        )
        RecipeComposition.objects.create(
            parent_recipe=self.hoofdrecept,
            child_recipe=self.voordeeg,
            role="voorbereiding",
            percentage=Decimal("30"),
            display_order=0,
        )

    def test_depth_sorting(self) -> None:
        """g) Desemstarter (depth=2) staat voor Voordeeg (depth=1) in preparation."""
        product = self._make_product(name="Drielaags-nest", recipe=self.hoofdrecept)
        ctx = self._make_ctx([(product, 10)])

        result = build_preparation_context(ctx, self.date_from, self.date_to, self.tenant.name)

        # Desemstarter (depth=2) should come before Voordeeg (depth=1)
        prep_labels = [s.label for s in result.preparation_sections]
        desem_idx = prep_labels.index("Desemstarter-nest")
        voor_idx = prep_labels.index("Voordeeg-nest")
        self.assertLess(desem_idx, voor_idx)

        # Voordeeg section has a ChildReference to Desemstarter
        voor_section = result.preparation_sections[voor_idx]
        self.assertEqual(len(voor_section.child_refs), 1)
        self.assertIn("Desemstarter-nest", voor_section.child_refs[0].label)
        self.assertIn("24u", voor_section.child_refs[0].label)

    def test_no_grandchild_reference(self) -> None:
        """h) Hoofddeeg heeft referentie naar Voordeeg, NIET naar Desemstarter."""
        product = self._make_product(name="Drielaags-nest-h", recipe=self.hoofdrecept)
        ctx = self._make_ctx([(product, 10)])

        result = build_preparation_context(ctx, self.date_from, self.date_to, self.tenant.name)

        # Find the Hoofddeeg section in production_sections
        hoofd_section = next(s for s in result.production_sections if s.label == "Drielaags-nest")

        child_ref_labels = [cr.label for cr in hoofd_section.child_refs]
        # Should have Voordeeg reference
        self.assertTrue(any("Voordeeg-nest" in lbl for lbl in child_ref_labels))
        # Should NOT have Desemstarter reference (grandchild)
        self.assertFalse(any("Desemstarter-nest" in lbl for lbl in child_ref_labels))


class GedeeldSubReceptTests(PreparationTestBase):
    """i) Twee producten delen hetzelfde sub-recept."""

    def test_shared_sub_recipe(self) -> None:
        """Gedeeld sub-recept combineert twee producten in 1 sectie."""
        desem = Recipe.objects.create(
            tenant=self.tenant,
            name="Gedeelde-desem",
            final_weight=Decimal("100"),
            is_active=True,
            prep_time_hours=24,
        )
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
            percentage=Decimal("100"),
            is_flour=False,
            display_order=1,
        )

        brood_a = self._make_composed_recipe("Brood-gedeeld-A", desem, "voorbereiding")
        brood_b = self._make_composed_recipe("Brood-gedeeld-B", desem, "voorbereiding")

        product_a = self._make_product(name="Product-gedeeld-A", recipe=brood_a)
        product_b = self._make_product(name="Product-gedeeld-B", recipe=brood_b)
        ctx = self._make_ctx([(product_a, 20), (product_b, 5)])

        result = build_preparation_context(ctx, self.date_from, self.date_to, self.tenant.name)

        # Desem section should have 2 non-None components
        desem_section = next(s for s in result.preparation_sections if s.label == "Gedeelde-desem")
        self.assertIsNotNone(desem_section.components[0])
        self.assertIsNotNone(desem_section.components[1])

        # Different weights due to different quantities (20 vs 5)
        comp_a = desem_section.components[0]
        comp_b = desem_section.components[1]
        assert comp_a is not None
        assert comp_b is not None
        grams_a = sum(ing.grams for ing in comp_a.ingredients)
        grams_b = sum(ing.grams for ing in comp_b.ingredients)
        self.assertGreater(grams_a, grams_b)

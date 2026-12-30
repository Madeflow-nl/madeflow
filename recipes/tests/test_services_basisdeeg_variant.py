"""Tests voor convert_to_variant: in-place "Variant van bestaand deeg" zonder dubbel-tellen.

De editor-actie moet een bestaand, volledig recept (eigen deeg + extra's) omzetten naar
de schone wrapper-vorm: het door het basisdeeg gedekte eigen deeg (losse ingredienten +
bloemhoudende sub-preps) verdwijnt, alleen de flour-loze extra's (soaker) blijven, plus
de basisdeeg-koppeling (rest-gewicht). Identiek aan wat de import-confirm produceert.
"""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from recipes.constants import ComponentRole
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.services.recipe_basisdeeg import convert_to_variant
from recipes.services.recipe_calc import calculate


class ConvertToVariantTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")
        self.zout = Ingredient.objects.get(tenant=self.tenant, name="Zout")
        self.zaad = Ingredient.objects.create(
            tenant=self.tenant, name="Lijnzaad", category="overig"
        )

    def _ing(
        self,
        recipe: Recipe,
        ingr: Ingredient,
        pct: int | str,
        flour: bool = False,
        order: int = 0,
    ) -> None:
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=ingr,
            percentage=Decimal(str(pct)),
            input_mode="pct",
            is_flour=flour,
            display_order=order,
        )

    def _build_dough_recipe(self, name: str) -> tuple[Recipe, Recipe, Recipe]:
        """Bouw een vol deeg-recept: desem -> voordeeg -> hoofddeeg (eigen ingredienten)."""
        desem = Recipe.objects.create(
            tenant=self.tenant,
            name=f"{name}-Desem",
            final_weight=Decimal("100"),
            prep_time_hours=16,
        )
        self._ing(desem, self.bloem, 100, flour=True, order=0)
        self._ing(desem, self.water, 100, order=1)

        voordeeg = Recipe.objects.create(
            tenant=self.tenant,
            name=f"{name}-Voordeeg",
            final_weight=Decimal("600"),
            prep_time_hours=12,
        )
        self._ing(voordeeg, self.bloem, 100, flour=True, order=0)
        self._ing(voordeeg, self.water, 100, order=1)
        RecipeComposition.objects.create(
            parent_recipe=voordeeg,
            child_recipe=desem,
            role=ComponentRole.VOORBEREIDING,
            percentage=Decimal("18"),
            display_order=0,
        )

        main = Recipe.objects.create(tenant=self.tenant, name=name, final_weight=Decimal("750"))
        self._ing(main, self.bloem, 100, flour=True, order=0)
        self._ing(main, self.water, 54, order=1)
        self._ing(main, self.zout, 2, order=2)
        RecipeComposition.objects.create(
            parent_recipe=main,
            child_recipe=voordeeg,
            role=ComponentRole.VOORBEREIDING,
            percentage=Decimal("30"),
            display_order=0,
        )
        return main, voordeeg, desem

    def _make_soaker(self, name: str = "Soaker") -> Recipe:
        soaker = Recipe.objects.create(
            tenant=self.tenant, name=name, final_weight=Decimal("200"), prep_time_hours=8
        )
        self._ing(soaker, self.zaad, 100, order=0)
        self._ing(soaker, self.water, 150, order=1)
        return soaker

    def test_convert_strips_eigen_deeg_houdt_extra(self) -> None:
        """convert_to_variant: 0 eigen ingredienten, basisdeeg + soaker, geen voordeeg-link."""
        liberte, _, _ = self._build_dough_recipe("Liberte")
        pain, pain_voordeeg, _ = self._build_dough_recipe("Pain")
        soaker = self._make_soaker()
        RecipeComposition.objects.create(
            parent_recipe=pain,
            child_recipe=soaker,
            role=ComponentRole.AFWERKING,
            percentage=Decimal("20"),
            display_order=1,
        )

        # Vooraf: Pain heeft eigen deeg-ingredienten + voordeeg + soaker
        self.assertEqual(pain.recipe_ingredients.count(), 3)

        convert_to_variant(recipe=pain, source_recipe=liberte, user=self.user)
        pain.refresh_from_db()

        # Geen eigen losse deeg-ingredienten meer (basisdeeg levert ze)
        self.assertEqual(pain.recipe_ingredients.count(), 0)
        # Precies een basisdeeg-koppeling naar Liberte (rest-gewicht)
        self.assertEqual(pain.components.filter(role=ComponentRole.BASISDEEG).count(), 1)
        bd = pain.components.get(role=ComponentRole.BASISDEEG)
        self.assertEqual(bd.child_recipe_id, liberte.id)
        self.assertIsNone(bd.percentage)
        # De bloemhoudende eigen voordeeg is gedropt (gedekt door basisdeeg)
        self.assertFalse(pain.components.filter(child_recipe=pain_voordeeg).exists())
        # De flour-loze soaker blijft als extra
        self.assertTrue(pain.components.filter(child_recipe=soaker).exists())

    def test_geen_dubbel_tellen_reconcilieert_met_schone_wrapper(self) -> None:
        """Na convert rekent Pain identiek aan een schoon-gebouwde referentie-wrapper."""
        liberte, _, _ = self._build_dough_recipe("Liberte")
        pain, _, _ = self._build_dough_recipe("Pain")
        soaker = self._make_soaker()
        RecipeComposition.objects.create(
            parent_recipe=pain,
            child_recipe=soaker,
            role=ComponentRole.AFWERKING,
            percentage=Decimal("20"),
            display_order=1,
        )

        # Referentie: een vanaf-nul schone wrapper (basisdeeg + zelfde soaker), geen eigen deeg
        ref = Recipe.objects.create(
            tenant=self.tenant, name="Ref Wrapper", final_weight=Decimal("850")
        )
        RecipeComposition.objects.create(
            parent_recipe=ref,
            child_recipe=liberte,
            role=ComponentRole.BASISDEEG,
            percentage=None,
            display_order=0,
        )
        RecipeComposition.objects.create(
            parent_recipe=ref,
            child_recipe=soaker,
            role=ComponentRole.AFWERKING,
            percentage=Decimal("20"),
            display_order=1,
        )

        convert_to_variant(recipe=pain, source_recipe=liberte, user=self.user)
        pain.refresh_from_db()
        pain.final_weight = Decimal("850")
        pain.save(update_fields=["final_weight"])

        r_pain = calculate(recipe=pain, quantity=9, stuksgewicht=Decimal("850"))
        r_ref = calculate(recipe=ref, quantity=9, stuksgewicht=Decimal("850"))
        self.assertEqual(r_pain.total_dough_weight, r_ref.total_dough_weight)
        self.assertEqual(r_pain.totals_per_ingredient, r_ref.totals_per_ingredient)
        # Bloem komt precies een keer voor (geen verdubbeling)
        self.assertEqual(r_pain.totals_per_ingredient, r_ref.totals_per_ingredient)

    # Eigen losse regels (bakkerstest 5 dec 2026: toerboter, cacao en chocolade waren na
    # "Variant maken" zonder melding weg).

    def _extra(self, naam: str) -> Ingredient:
        return Ingredient.objects.create(tenant=self.tenant, name=naam, category="overig")

    def test_extra_met_percentage_blijft_en_rekent_op_het_basismeel(self) -> None:
        liberte, _, _ = self._build_dough_recipe("Liberte")
        pain, _, _ = self._build_dough_recipe("Pain")
        rozijnen = self._extra("Rozijnen test")
        self._ing(pain, rozijnen, 25, order=3)

        resultaat = convert_to_variant(recipe=pain, source_recipe=liberte, user=self.user)

        self.assertEqual(resultaat.gebleven, ("Rozijnen test",))
        self.assertEqual(set(resultaat.vervallen), {"Tarwebloem", "Water / H2O", "Zout"})
        eigen = list(pain.recipe_ingredients.values_list("ingredient__name", "percentage"))
        self.assertEqual(eigen, [("Rozijnen test", Decimal("25.00"))])

        # Gelijk aan een schoon gebouwde variant met dezelfde extra.
        ref = Recipe.objects.create(tenant=self.tenant, name="Ref", final_weight=Decimal("750"))
        RecipeComposition.objects.create(
            parent_recipe=ref, child_recipe=liberte, role=ComponentRole.BASISDEEG, percentage=None
        )
        self._ing(ref, rozijnen, 25, order=0)
        r_pain = calculate(recipe=pain, quantity=4, stuksgewicht=Decimal("750"))
        r_ref = calculate(recipe=ref, quantity=4, stuksgewicht=Decimal("750"))
        self.assertEqual(r_pain.totals_per_ingredient, r_ref.totals_per_ingredient)
        self.assertGreater(r_pain.totals_per_ingredient["Rozijnen test"], Decimal("0"))

    def test_regel_met_alleen_grammen_vervalt_en_wordt_gemeld(self) -> None:
        liberte, _, _ = self._build_dough_recipe("Liberte")
        croissant = Recipe.objects.create(
            tenant=self.tenant, name="Croissant", final_weight=Decimal("70")
        )
        toerboter = self._extra("Toerboter test")
        RecipeIngredient.objects.create(
            recipe=croissant,
            ingredient=toerboter,
            percentage=None,
            amount_grams=Decimal("250"),
            input_mode="gram",
            display_order=0,
        )

        resultaat = convert_to_variant(recipe=croissant, source_recipe=liberte, user=self.user)

        self.assertEqual(resultaat.gebleven, ())
        self.assertEqual(resultaat.vervallen, ("Toerboter test",))
        self.assertEqual(croissant.recipe_ingredients.count(), 0)

    def test_extra_die_het_basisdeeg_al_levert_vervalt(self) -> None:
        liberte, _, _ = self._build_dough_recipe("Liberte")
        recept = Recipe.objects.create(
            tenant=self.tenant, name="Extra", final_weight=Decimal("700")
        )
        self._ing(recept, self.bloem, 100, flour=True, order=0)
        self._ing(recept, self.zout, 2, order=1)

        resultaat = convert_to_variant(recipe=recept, source_recipe=liberte, user=self.user)

        self.assertEqual(resultaat.gebleven, ())
        self.assertEqual(recept.recipe_ingredients.count(), 0)

    def test_ingredient_uit_een_subrecept_van_de_bron_telt_als_geleverd(self) -> None:
        """Lijnzaad zit niet in het hoofddeeg van de bron maar wel in zijn soaker."""
        liberte, _, _ = self._build_dough_recipe("Liberte")
        RecipeComposition.objects.create(
            parent_recipe=liberte,
            child_recipe=self._make_soaker("Bronsoaker"),
            role=ComponentRole.VOORBEREIDING,
            percentage=Decimal("20"),
            display_order=5,
        )
        pain, _, _ = self._build_dough_recipe("Pain")
        self._ing(pain, self.zaad, 10, order=3)

        resultaat = convert_to_variant(recipe=pain, source_recipe=liberte, user=self.user)

        self.assertIn("Lijnzaad", resultaat.vervallen)
        self.assertEqual(pain.recipe_ingredients.count(), 0)

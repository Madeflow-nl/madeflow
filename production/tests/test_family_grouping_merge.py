"""Tests voor wrapper-data merge in shared hoofddeeg-sectie van ProductFamily.

Wrappers (recepten met een basisdeeg-compositie) worden normaal als eigen
FamilySection gerenderd. Door de merge in `_merge_wrapper_sections` verhuizen
hun ingredient-rijen en child_refs naar het shared basisdeeg-blok, zodat er
één hoofddeeg-blok per familie ontstaat waarin producten die de extra niet
gebruiken None/0 tonen in die cel.
"""

from __future__ import annotations

from decimal import Decimal

from production.services.family_grouping import group_families
from production.tests.test_family_grouping import FamilyGroupingTestBase
from recipes.constants import ComponentRole
from recipes.models import Recipe, RecipeComposition, RecipeIngredient


class WrapperMergeTests(FamilyGroupingTestBase):
    """Wrapper-data (eigen ingredient, voorbereiding, afwerking) merged in shared hoofddeeg-blok."""

    def _wrapper_with_prep(
        self,
        name: str,
        basisdeeg: Recipe,
        prep_name: str,
    ) -> tuple[Recipe, Recipe]:
        """Wrapper zonder eigen ingredienten, met basisdeeg + 1 voorbereiding."""
        prep = Recipe.objects.create(
            tenant=self.tenant,
            name=prep_name,
            final_weight=Decimal("200"),
            is_active=True,
        )
        RecipeIngredient.objects.create(
            recipe=prep,
            ingredient=self.water,
            percentage=None,
            input_mode="gram",
            amount_grams=Decimal("100"),
            is_flour=False,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=prep,
            ingredient=self.tarwebloem,
            percentage=None,
            input_mode="gram",
            amount_grams=Decimal("100"),
            is_flour=True,
            display_order=1,
        )
        wrapper = Recipe.objects.create(
            tenant=self.tenant,
            name=name,
            final_weight=Decimal("500"),
            is_active=True,
        )
        RecipeComposition.objects.create(
            parent_recipe=wrapper,
            child_recipe=basisdeeg,
            role=ComponentRole.BASISDEEG,
            percentage=None,
            display_order=0,
        )
        RecipeComposition.objects.create(
            parent_recipe=wrapper,
            child_recipe=prep,
            role=ComponentRole.VOORBEREIDING,
            percentage=None,
            amount_grams=Decimal("200"),
            display_order=1,
        )
        return wrapper, prep

    def test_wrapper_preparation_ref_merges_into_shared_hoofddeeg(self) -> None:
        """Voorbereiding van wrapper verschijnt als child_ref in shared hoofddeeg."""
        basis = self._basisdeeg("FG-WrMergeBasis")
        plain_wrapper = self._wrapper_with_basisdeeg("FG-WrMergePlain", basis)
        extra_wrapper, _prep = self._wrapper_with_prep(
            "FG-WrMergeExtra", basis, "FG-WrMergeExtra-Walnoten"
        )
        p_plain = self._product("FG-WrMergePlain", plain_wrapper)
        p_extra = self._product("FG-WrMergeExtra", extra_wrapper)

        prep_ctx = self._prep_ctx([(p_plain, 5), (p_extra, 3)])
        families = group_families(prep_ctx, self.tenant)

        self.assertEqual(len(families), 1)
        fam = families[0]
        hoofddeeg_labels = [s.label for s in fam.sections if s.role == "hoofddeeg"]
        self.assertEqual(
            hoofddeeg_labels,
            ["FG-WrMergeBasis"],
            f"Verwacht één shared hoofddeeg (basisdeeg), kreeg {hoofddeeg_labels!r}",
        )
        shared = next(s for s in fam.sections if s.role == "hoofddeeg")
        prep_ref_labels = [r.label for r in shared.child_refs]
        self.assertIn(
            "FG-WrMergeExtra-Walnoten",
            prep_ref_labels,
            f"Verwacht voorbereiding-ref in shared hoofddeeg, kreeg {prep_ref_labels!r}",
        )

    def test_basisdeeg_ref_is_not_merged_as_self_reference(self) -> None:
        """Basisdeeg-compositie op een wrapper mag geen zelfverwijzing opleveren in shared hoofddeeg."""
        basis = self._basisdeeg("FG-WrNoSelfBasis")
        extra_wrapper, _ = self._wrapper_with_prep(
            "FG-WrNoSelfExtra", basis, "FG-WrNoSelfExtra-Prep"
        )
        p_extra = self._product("FG-WrNoSelfExtra", extra_wrapper)

        prep_ctx = self._prep_ctx([(p_extra, 2)])
        families = group_families(prep_ctx, self.tenant)

        shared = next(s for s in families[0].sections if s.role == "hoofddeeg")
        basisdeeg_refs = [r for r in shared.child_refs if r.role == "basisdeeg"]
        self.assertEqual(
            basisdeeg_refs,
            [],
            f"Basisdeeg-refs horen niet in shared hoofddeeg (zelfverwijzing), kreeg {basisdeeg_refs!r}",
        )
        self_refs = [r for r in shared.child_refs if r.label == shared.label]
        self.assertEqual(
            self_refs,
            [],
            f"Zelfverwijzing in shared hoofddeeg is niet toegestaan, kreeg {self_refs!r}",
        )

    def test_loose_family_is_not_affected_by_merge(self) -> None:
        """Loose 1-product familie heeft basis_recipe_name='' en wordt niet gemerged."""
        loose_recipe = self._basisdeeg("FG-LooseOnly")
        p_loose = self._product("FG-LooseOnly", loose_recipe)

        prep_ctx = self._prep_ctx([(p_loose, 1)])
        families = group_families(prep_ctx, self.tenant)

        self.assertEqual(len(families), 1)
        fam = families[0]
        self.assertEqual(fam.basis_recipe_name, "")
        self.assertTrue(
            any(s.role == "hoofddeeg" for s in fam.sections),
            "Loose familie moet zijn hoofddeeg-sectie behouden",
        )

"""Tests for family_grouping service.

Groepeert producten per basisdeeg-familie bovenop een PreparationContext.
Losse recepten (zonder basisdeeg) krijgen elk een eigen eenpersoons-familie.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from production.dataclasses import (
    CategoryData,
    DayQuantities,
    PreparationContext,
    ProductData,
    ProductionContext,
    TotalData,
)
from production.services.family_grouping import group_families
from production.services.preparation import build_preparation_context
from products.models import Product, VatCategory
from recipes.constants import ComponentRole
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient


class FamilyGroupingTestBase(MadeFlowTestCase):
    """Shared setup: seeded ingredients, helper builders voor recepten en producten."""

    def setUp(self) -> None:
        super().setUp()
        self.vat = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="hoog",
            defaults={"name": "BTW Hoog", "rate": Decimal("0.2100")},
        )[0]
        self.tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")
        self.zout = Ingredient.objects.get(tenant=self.tenant, name="Zout")
        self.day = date(2026, 3, 18)

    def _basisdeeg(self, name: str, *, tenant: Tenant | None = None) -> Recipe:
        """Maak een basisdeeg-recept (standalone, heeft bloem + water + zout)."""
        t = tenant or self.tenant
        recipe = Recipe.objects.create(
            tenant=t,
            name=name,
            final_weight=Decimal("500"),
            is_active=True,
        )
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=self.water,
            percentage=Decimal("65"),
            input_mode="pct",
            is_flour=False,
            display_order=1,
        )
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=self.zout,
            percentage=Decimal("2"),
            input_mode="pct",
            is_flour=False,
            display_order=2,
        )
        return recipe

    def _wrapper_with_basisdeeg(
        self,
        name: str,
        basisdeeg: Recipe,
        *,
        tenant: Tenant | None = None,
    ) -> Recipe:
        """Maak een wrapper-recept dat een basisdeeg bevat via RecipeComposition."""
        t = tenant or self.tenant
        recipe = Recipe.objects.create(
            tenant=t,
            name=name,
            final_weight=Decimal("500"),
            is_active=True,
        )
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=self.water,
            percentage=Decimal("60"),
            input_mode="pct",
            is_flour=False,
            display_order=1,
        )
        RecipeComposition.objects.create(
            parent_recipe=recipe,
            child_recipe=basisdeeg,
            role=ComponentRole.BASISDEEG,
            percentage=Decimal("80"),
            display_order=0,
        )
        return recipe

    def _product(
        self,
        name: str,
        recipe: Recipe,
        *,
        tenant: Tenant | None = None,
        weight_grams: int = 500,
    ) -> Product:
        t = tenant or self.tenant
        return Product.objects.create(
            name=name,
            sku=f"FG-{name}",
            is_active=True,
            vat_category=self.vat,
            recipe=recipe,
            weight_grams=weight_grams,
            tenant=t,
        )

    def _prep_ctx(self, rows: list[tuple[Product, int]]) -> PreparationContext:
        product_datas: list[ProductData] = []
        for product, qty in rows:
            product_datas.append(
                ProductData(
                    product_id=product.id,
                    product_name=product.name,
                    has_recipe=product.recipe_id is not None,
                    weight_grams=product.weight_grams,
                    per_day={self.day: DayQuantities(order_qty=qty, stock_qty=0, total=qty)},
                    grand_total=TotalData(order=qty, stock=0, total=qty),
                )
            )
        ctx = ProductionContext(
            days=[self.day],
            categories=[
                CategoryData(
                    name="Brood",
                    display_order=0,
                    products=product_datas,
                    day_totals={self.day: TotalData()},
                    category_grand_total=TotalData(),
                )
            ],
            day_totals={self.day: TotalData()},
            grand_total=TotalData(),
        )
        return build_preparation_context(ctx, self.day, self.day, self.tenant.name)


class SharedBasisdeegFamilyTests(FamilyGroupingTestBase):
    """Twee producten met hetzelfde basisdeeg horen in één familie."""

    def test_two_products_share_basisdeeg(self) -> None:
        zondag = self._basisdeeg("FG-Zondag")
        cereal = self._wrapper_with_basisdeeg("FG-Cereal", zondag)
        spelt = self._wrapper_with_basisdeeg("FG-Spelt", zondag)
        p_cereal = self._product("FG-Cereal", cereal)
        p_spelt = self._product("FG-Spelt", spelt)

        prep = self._prep_ctx([(p_cereal, 8), (p_spelt, 12)])
        families = group_families(prep, self.tenant)

        self.assertEqual(len(families), 1)
        fam = families[0]
        self.assertEqual(fam.label, "FG-Zondag")
        self.assertEqual(fam.basis_recipe_name, "FG-Zondag")
        self.assertEqual([p.product_name for p in fam.products], ["FG-Cereal", "FG-Spelt"])
        self.assertEqual([p.quantity for p in fam.products], [8, 12])

    def test_column_order_is_alphabetical_by_product_name(self) -> None:
        basis = self._basisdeeg("FG-Masteluin")
        wrapped_a = self._wrapper_with_basisdeeg("FG-Mast Zacht", basis)
        wrapped_b = self._wrapper_with_basisdeeg("FG-Mast Rozijn", basis)
        prod_a = self._product("FG-Mast Zacht", wrapped_a)
        prod_b = self._product("FG-Mast Rozijn", wrapped_b)

        # Omgekeerde insertie-volgorde: de sortering moet consistent alfabetisch zijn.
        prep = self._prep_ctx([(prod_a, 5), (prod_b, 10)])
        families = group_families(prep, self.tenant)

        self.assertEqual(len(families), 1)
        self.assertEqual(
            [p.product_name for p in families[0].products],
            ["FG-Mast Rozijn", "FG-Mast Zacht"],
        )


class LooseRecipeFamilyTests(FamilyGroupingTestBase):
    """Producten zonder basisdeeg krijgen een eigen eenpersoons-familie."""

    def test_product_without_basisdeeg_is_single_family(self) -> None:
        recipe = self._basisdeeg("FG-Stokbrood")
        product = self._product("FG-Stokbrood", recipe)

        prep = self._prep_ctx([(product, 4)])
        families = group_families(prep, self.tenant)

        self.assertEqual(len(families), 1)
        fam = families[0]
        self.assertEqual(fam.label, "FG-Stokbrood")
        self.assertEqual(fam.basis_recipe_name, "")
        self.assertEqual(len(fam.products), 1)

    def test_mix_of_loose_and_shared_families(self) -> None:
        basis = self._basisdeeg("FG-Liberte")
        germe = self._wrapper_with_basisdeeg("FG-Germe", basis)
        stokbrood = self._basisdeeg("FG-Stokbrood")
        p_germe = self._product("FG-Germe", germe)
        p_stok = self._product("FG-Stokbrood", stokbrood)

        prep = self._prep_ctx([(p_germe, 6), (p_stok, 3)])
        families = group_families(prep, self.tenant)

        labels = sorted(f.label for f in families)
        self.assertEqual(labels, ["FG-Liberte", "FG-Stokbrood"])
        liberte = next(f for f in families if f.label == "FG-Liberte")
        stok_fam = next(f for f in families if f.label == "FG-Stokbrood")
        self.assertEqual([p.product_name for p in liberte.products], ["FG-Germe"])
        self.assertEqual(liberte.basis_recipe_name, "FG-Liberte")
        self.assertEqual([p.product_name for p in stok_fam.products], ["FG-Stokbrood"])
        self.assertEqual(stok_fam.basis_recipe_name, "")


class BasisdeegTargetAsProductTests(FamilyGroupingTestBase):
    """Recept dat ZELF als basisdeeg-target wordt gebruikt én als product verkocht wordt.

    Productie-scenario: Zondag is een basisdeeg (Cereal, Rozijnen wrappen het),
    maar Zondagsbrood is óók een los product met recipe=Zondag. Beide moeten
    in dezelfde Zondag-familie vallen, niet in twee losse families.
    """

    def test_basisdeeg_target_product_joins_its_own_family(self) -> None:
        basis = self._basisdeeg("FG-Zondag")
        wrapper_a = self._wrapper_with_basisdeeg("FG-Cereal", basis)
        wrapper_b = self._wrapper_with_basisdeeg("FG-Rozijnen", basis)

        p_direct = self._product("FG-Zondagsbrood", basis)
        p_cereal = self._product("FG-Cereal", wrapper_a)
        p_rozijnen = self._product("FG-Rozijnen", wrapper_b)

        prep = self._prep_ctx([(p_direct, 10), (p_cereal, 6), (p_rozijnen, 8)])
        families = group_families(prep, self.tenant)

        self.assertEqual(len(families), 1)
        fam = families[0]
        self.assertEqual(fam.label, "FG-Zondag")
        self.assertEqual(fam.basis_recipe_name, "FG-Zondag")
        self.assertEqual(
            [p.product_name for p in fam.products],
            ["FG-Cereal", "FG-Rozijnen", "FG-Zondagsbrood"],
        )

    def test_multiple_variants_of_basisdeeg_target_product(self) -> None:
        """Zondag + Zondag KLEIN (zelfde recipe) horen bij elkaar, niet in twee losse families."""
        basis = self._basisdeeg("FG-Zondag2")
        wrapper = self._wrapper_with_basisdeeg("FG-Cereal2", basis)

        p_groot = self._product("FG-Zondag Groot", basis, weight_grams=750)
        p_klein = self._product("FG-Zondag Klein", basis, weight_grams=450)
        p_wrap = self._product("FG-Cereal2", wrapper)

        prep = self._prep_ctx([(p_groot, 4), (p_klein, 6), (p_wrap, 8)])
        families = group_families(prep, self.tenant)

        self.assertEqual(len(families), 1)
        fam = families[0]
        self.assertEqual(fam.label, "FG-Zondag2")
        self.assertEqual(len(fam.products), 3)


class SectionFilteringTests(FamilyGroupingTestBase):
    """Secties die voor geen enkel familie-product data bevatten, vallen weg."""

    def test_section_without_family_data_is_skipped(self) -> None:
        basis_a = self._basisdeeg("FG-BasisA")
        basis_b = self._basisdeeg("FG-BasisB")
        prod_a = self._product("FG-ProductA", self._wrapper_with_basisdeeg("FG-WrapperA", basis_a))
        prod_b = self._product("FG-ProductB", self._wrapper_with_basisdeeg("FG-WrapperB", basis_b))

        prep = self._prep_ctx([(prod_a, 5), (prod_b, 5)])
        families = group_families(prep, self.tenant)

        self.assertEqual(len(families), 2)
        # Elke familie bevat alleen secties waar minstens één eigen product data heeft.
        for fam in families:
            for section in fam.sections:
                has_any = any(
                    (ing.weights_per_product[idx] is not None)
                    for idx in range(len(fam.products))
                    for ing in section.ingredients
                )
                # Een sectie met alleen child_refs en geen ingredients mag blijven
                # als de child_ref gewichten heeft voor een family-product.
                has_ref = any(
                    (ref.weights[idx] is not None)
                    for idx in range(len(fam.products))
                    for ref in section.child_refs
                )
                self.assertTrue(
                    has_any or has_ref,
                    f"Sectie {section.label!r} heeft geen data voor familie {fam.label!r}",
                )


class SectionContentTests(FamilyGroupingTestBase):
    """Ingrediënt-gewichten en subtotalen volgen de family-productvolgorde."""

    def test_subtotal_per_product_matches_family_order(self) -> None:
        basis = self._basisdeeg("FG-FamBasis")
        wrapped = self._wrapper_with_basisdeeg("FG-FamWrapped", basis)
        prod = self._product("FG-FamProduct", wrapped)

        prep = self._prep_ctx([(prod, 10)])
        families = group_families(prep, self.tenant)

        self.assertEqual(len(families), 1)
        fam = families[0]
        self.assertEqual(len(fam.products), 1)
        for section in fam.sections:
            self.assertEqual(len(section.subtotal_per_product), len(fam.products))
            for ing in section.ingredients:
                self.assertEqual(len(ing.weights_per_product), len(fam.products))


class TenantIsolationTests(FamilyGroupingTestBase):
    """Basisdeeg-koppelingen van andere tenants mogen niet lekken."""

    def test_other_tenant_basisdeeg_does_not_leak(self) -> None:
        other_tenant = Tenant.objects.create(name="Andere Bakker", slug="andere-bakker")
        # Seed ingredients for other tenant (copy from primary).
        for ing in [self.tarwebloem, self.water, self.zout]:
            Ingredient.objects.get_or_create(
                tenant=other_tenant,
                name=ing.name,
                defaults={"category": ing.category, "unit": ing.unit},
            )
        # Other tenant: eigen basisdeeg + wrapper met koppeling, maar NIET gebruikt in prep_ctx.
        other_basis = self._basisdeeg("FG-OtherBasis", tenant=other_tenant)
        self._wrapper_with_basisdeeg("FG-OtherWrapper", other_basis, tenant=other_tenant)

        # Primary tenant: een standalone basisdeeg-recept zonder compositie.
        primary = self._basisdeeg("FG-PrimaireBrood")
        product = self._product("FG-PrimaireBrood", primary)

        prep = self._prep_ctx([(product, 4)])
        families = group_families(prep, self.tenant)

        # FG-PrimaireBrood hoort als losse familie te verschijnen - niet gegroepeerd met iets
        # van de andere tenant.
        self.assertEqual(len(families), 1)
        self.assertEqual(families[0].label, "FG-PrimaireBrood")
        self.assertEqual(families[0].basis_recipe_name, "")

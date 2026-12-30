"""Producten die DIRECT hetzelfde recept delen (zonder basisdeeg) horen in een familie.

Een deeg dat in meerdere vormen wordt gebakken (bv. Pain Gris als brood, stokbrood en
epi) wordt vaak gemodelleerd als een recept met meerdere producten eraan gekoppeld.
Voorheen kreeg elk product een eigen loose-familie -> "losse recepten". Nu groeperen ze
tot een familie met kolom-per-product.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from core.test_base import MadeFlowTestCase
from production.dataclasses import (
    CategoryData,
    DayQuantities,
    PreparationContext,
    PreparationProduct,
    ProductData,
    ProductionContext,
    TotalData,
)
from production.services.family_grouping import group_families
from production.services.preparation import build_preparation_context
from products.models import Product, VatCategory
from recipes.constants import ComponentRole
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient


class SharedRecipeFamilyTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.vat = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="hoog",
            defaults={"name": "BTW Hoog", "rate": Decimal("0.21")},
        )[0]
        self.bloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")
        self.zout = Ingredient.objects.get(tenant=self.tenant, name="Zout")

        voordeeg = Recipe.objects.create(
            tenant=self.tenant, name="Voordeeg", final_weight=Decimal("600"), prep_time_hours=8
        )
        self._ing(voordeeg, self.bloem, 100, flour=True, order=0)
        self._ing(voordeeg, self.water, 100, order=1)

        # Verlies op 0 pinnen: deze tests gaan over familie-groepering en de
        # subtotaal-reconciliatie, niet over de verlies-cascade (C2-tests dekken die).
        self.pain_gris = Recipe.objects.create(
            tenant=self.tenant,
            name="Pain Gris",
            final_weight=Decimal("800"),
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )
        self._ing(self.pain_gris, self.bloem, 100, flour=True, order=0)
        self._ing(self.pain_gris, self.water, 60, order=1)
        self._ing(self.pain_gris, self.zout, 2, order=2)
        RecipeComposition.objects.create(
            parent_recipe=self.pain_gris,
            child_recipe=voordeeg,
            role=ComponentRole.VOORBEREIDING,
            percentage=Decimal("30"),
            display_order=0,
        )

        # Drie producten, allemaal hetzelfde recept (verschillende vorm/gewicht)
        self.p1 = self._product("Pain Gris", "PG", 800)
        self.p2 = self._product("Stokbrood", "ST", 600)
        self.p3 = self._product("Stokbrood Epi half", "EP", 300)
        self.day = date(2026, 3, 26)

    def _ing(
        self, recipe: Recipe, ingr: Ingredient, pct: int, flour: bool = False, order: int = 0
    ) -> None:
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=ingr,
            percentage=Decimal(str(pct)),
            input_mode="pct",
            is_flour=flour,
            display_order=order,
        )

    def _product(self, name: str, sku: str, weight: int) -> Product:
        return Product.objects.create(
            name=name,
            sku=sku,
            is_active=True,
            vat_category=self.vat,
            recipe=self.pain_gris,
            weight_grams=weight,
            tenant=self.tenant,
        )

    def _ctx(self, items: list[tuple[Product, int]]) -> ProductionContext:
        pds = [
            ProductData(
                product_id=p.id,
                product_name=p.name,
                has_recipe=True,
                weight_grams=p.weight_grams,
                per_day={self.day: DayQuantities(order_qty=q, stock_qty=0, total=q)},
                grand_total=TotalData(order=q, stock=0, total=q),
            )
            for p, q in items
        ]
        return ProductionContext(
            days=[self.day],
            categories=[
                CategoryData(
                    name="T",
                    display_order=0,
                    products=pds,
                    day_totals={self.day: TotalData()},
                    category_grand_total=TotalData(),
                )
            ],
            day_totals={self.day: TotalData()},
            grand_total=TotalData(),
        )

    def test_drie_producten_een_recept_een_familie(self) -> None:
        prep = build_preparation_context(
            self._ctx([(self.p1, 9), (self.p2, 2), (self.p3, 1)]), self.day, self.day, "T"
        )
        families = group_families(prep, self.tenant)

        self.assertEqual(len(families), 1)
        fam = families[0]
        self.assertEqual(fam.label, "Pain Gris")
        self.assertEqual(len(fam.products), 3)

        # Hoofddeeg-subtotaal per product == 9x800 / 2x600 / 1x300 (reconcilieert, geen dubbel)
        main = next(s for s in fam.sections if s.role == "hoofddeeg")
        self.assertEqual(
            main.subtotal_per_product,
            [Decimal("7200.00"), Decimal("1200.00"), Decimal("300.01")],
        )
        # De voordeeg-verwijzing in het hoofddeeg matcht het voordeeg-productie-subtotaal
        voordeeg = next(s for s in fam.sections if s.role == "voorbereiding")
        ref = next(c for c in main.child_refs if "Voordeeg" in c.label)
        self.assertEqual(ref.weights, voordeeg.subtotal_per_product)

    def test_enkel_product_blijft_eigen_familie(self) -> None:
        """Een recept met maar een product groepeert niet (label = productnaam, ongewijzigd)."""
        prep = build_preparation_context(self._ctx([(self.p1, 9)]), self.day, self.day, "T")
        families = group_families(prep, self.tenant)
        self.assertEqual(len(families), 1)
        self.assertEqual(len(families[0].products), 1)

    def test_varianten_delen_parent_recept_een_familie(self) -> None:
        """Varianten (recipe_id=None, recept op de parent) groeperen via het parent-recept.

        Een product met varianten (bijv. Houthakker in 400/800/1500g) heeft het recept op
        het hoofdproduct; de varianten hebben recipe_id=None. group_families moet het
        effectieve recept (parent) resolven zodat ze in een familie komen i.p.v. losse
        recepten per maat. (De calc-render van varianten zit in _effective_recipe in
        preparation.py; hier testen we puur de groepering.)
        """
        parent = Product.objects.create(
            name="Houthakker",
            sku="HH",
            is_active=True,
            vat_category=self.vat,
            recipe=self.pain_gris,
            weight_grams=800,
            tenant=self.tenant,
        )
        v400 = Product.objects.create(
            name="Houthakker",
            variant_name="400",
            parent=parent,
            sku="HH400",
            is_active=True,
            vat_category=self.vat,
            recipe=None,
            weight_grams=400,
            tenant=self.tenant,
        )
        v1500 = Product.objects.create(
            name="Houthakker",
            variant_name="1500",
            parent=parent,
            sku="HH1500",
            is_active=True,
            vat_category=self.vat,
            recipe=None,
            weight_grams=1500,
            tenant=self.tenant,
        )

        prep = PreparationContext(
            products=[
                PreparationProduct(
                    product_id=p.id,
                    product_name=p.variant_name or p.name,
                    quantity=q,
                    weight_g=p.weight_grams or 0,
                    portioneergewicht_g=p.weight_grams or 0,
                )
                for p, q in [(parent, 1), (v400, 2), (v1500, 1)]
            ],
            preparation_sections=[],
            production_sections=[],
            date_from=self.day,
            date_to=self.day,
            bakery_name="T",
        )
        families = group_families(prep, self.tenant)

        self.assertEqual(len(families), 1)
        self.assertEqual(len(families[0].products), 3)
        self.assertEqual(families[0].label, "Pain Gris")

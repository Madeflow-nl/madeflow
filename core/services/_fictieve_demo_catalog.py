"""Eigen voorbeeldinhoud, uitsluitend aangeroepen door de afgeschermde demo-service."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from core.models import Tenant
from pricing.utils import incl_to_excl
from products.models import PriceCategory, Product, ProductCategory, ProductPrice, VatCategory
from recipes.constants import IngredientCategory, InputMode
from recipes.models import Ingredient, Recipe, RecipeCategory
from recipes.services.calc.pas_toe.herstel import zet_rijen_als_vorm
from recipes.services.calc.schrijf import GewensteRegel

# audit: geen gebruikersactie - interne datasethelper; orchestrator logt de volledige vulling.


@dataclass(frozen=True)
class DemoCatalog:
    products: tuple[Product, ...]
    retail: PriceCategory
    business: PriceCategory


def _seed_catalog(tenant: Tenant) -> DemoCatalog:
    vat = VatCategory.objects.create(
        tenant=tenant, name="Demo 9%", slug="demo-laag", rate=Decimal("0.09")
    )
    retail = PriceCategory.objects.create(
        tenant=tenant,
        name="Demo particulier",
        slug="retail",
        is_default=True,
        display_incl_vat=True,
        # Afrekenen bij afhalen kan alleen bij afhalen; bezorgen betaalt online. In een demo
        # start "online betalen" geen echte betaling.
        allowed_payment_methods=["cod", "mollie"],
    )
    business = PriceCategory.objects.create(
        tenant=tenant,
        name="Demo zakelijk",
        slug="demo-zakelijk",
        display_incl_vat=False,
        allowed_payment_methods=["on_account"],
    )
    category = ProductCategory.objects.create(
        tenant=tenant, name="Voorbeeldassortiment", slug="voorbeeld", show_in_pos=True
    )
    recipe_category = RecipeCategory.objects.create(tenant=tenant, name="Voorbeeldrecepten")
    ingredients = _seed_ingredients(tenant)
    products = tuple(
        _seed_product(
            tenant, category, recipe_category, ingredients, vat, retail, business, index, spec
        )
        for index, spec in enumerate(
            (
                ("Voorbeeldbrood", 800, "4.00"),
                ("Voorbeeldbol", 80, "0.80"),
                ("Voorbeeldstok", 300, "2.50"),
            ),
            start=1,
        )
    )
    return DemoCatalog(products, retail, business)


def _seed_ingredients(tenant: Tenant) -> tuple[Ingredient, ...]:
    return tuple(
        Ingredient.objects.create(tenant=tenant, name=name, category=category, allergens=allergens)
        for name, category, allergens in (
            ("Voorbeeldbloem", IngredientCategory.BLOEM, ["gluten"]),
            ("Voorbeeldwater", IngredientCategory.VLOEISTOF, []),
            ("Voorbeeldzout", IngredientCategory.ZOUT, []),
            ("Voorbeeldgist", IngredientCategory.GIST_DESEM, []),
        )
    )


def _seed_recipe(
    tenant: Tenant,
    category: RecipeCategory,
    ingredients: tuple[Ingredient, ...],
    name: str,
    weight: int,
) -> Recipe:
    recipe = Recipe.objects.create(
        tenant=tenant,
        category=category,
        name=f"{name} (fictief recept)",
        final_weight=Decimal(weight),
        input_mode=InputMode.PCT,
        production_loss=Decimal("0"),
        bake_loss=Decimal("0"),
        notes="Fictieve rekenvoorbeelden; geen gevalideerde productie- of voedingsspecificatie.",
    )
    # Via de vorm (R11c): per regel één getal, de batch die het scherm toont.
    zet_rijen_als_vorm(
        recipe,
        [
            GewensteRegel(
                ingredient_id=ingredient.pk,
                percentage=Decimal(percentage),
                amount_grams=None,
                input_mode=InputMode.PCT,
                is_flour=index == 0,
                display_order=index,
            )
            for index, (ingredient, percentage) in enumerate(
                zip(ingredients, ("100", "65", "2", "1"), strict=True)
            )
        ],
        [],
    )
    return recipe


def _seed_product(
    tenant: Tenant,
    category: ProductCategory,
    recipe_category: RecipeCategory,
    ingredients: tuple[Ingredient, ...],
    vat: VatCategory,
    retail: PriceCategory,
    business: PriceCategory,
    index: int,
    spec: tuple[str, int, str],
) -> Product:
    name, weight, price = spec
    recipe = _seed_recipe(tenant, recipe_category, ingredients, name, weight)
    product = Product.objects.create(
        tenant=tenant,
        name=name,
        sku=f"DEMO-{index:03d}",
        weight_grams=weight,
        vat_category=vat,
        recipe=recipe,
        recipe_synced_at=recipe.updated_at,
        short_description="Fictief voorbeeldproduct voor deze lokale demo.",
        description="Dit product, de prijs en het recept zijn uitsluitend voorbeeldgegevens.",
        ingredients_text="Voorbeeldbloem, voorbeeldwater, voorbeeldzout, voorbeeldgist",
        allergens=["gluten"],
        is_featured=True,
        display_order=index,
    )
    product.categories.add(category)
    base_price = incl_to_excl(Decimal(price), vat.rate)
    ProductPrice.objects.create(product=product, category=retail, price=base_price)
    ProductPrice.objects.create(
        product=product, category=business, price=base_price * Decimal("0.8")
    )
    return product

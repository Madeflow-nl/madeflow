"""Export logic voor copy_tenant_content management command.

Zie `docs/features/copy-tenant-content.md` voor de werkwijze en scope.
Dit bestand bevat de read-only export functies die een JSON snapshot
bouwen uit de bron-tenant. Is veilig op prod te draaien omdat er geen
writes gedaan worden.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from branding.models import BrandKit, ShowcaseCard
from core.management.commands.copy_tenant_content import (
    SCHEMA_VERSION,
    TENANT_SAFE_FIELDS,
    _serialize_simple_fields,
    _serialize_value,
)
from core.models import Tenant
from products.models import (
    Keuzelijst,
    PriceCategory,
    Product,
    ProductCategory,
    ProductKeuzelijst,
    ProductOption,
    ProductPrice,
    VatCategory,
)
from recipes.models import (
    Ingredient,
    PreparationStep,
    Recipe,
    RecipeCategory,
    RecipeComposition,
    RecipeIngredient,
)
from site_settings.models import BakerySettings


def export_tenant_content(source_tenant: Tenant) -> dict[str, Any]:
    """Return een JSON-safe dict met alle in-scope content van source_tenant.

    Pure functie: leest uit de DB, doet geen writes. Kan veilig op prod
    worden gedraaid. Neemt geen PII, geen EncryptedCharField, geen email.
    """
    data: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "exported_at": datetime.utcnow().isoformat() + "Z",
        "source_tenant_pk": source_tenant.pk,
        "source_tenant_slug": source_tenant.slug,
        "tenant_settings": {
            name: _serialize_value(getattr(source_tenant, name))
            for name in TENANT_SAFE_FIELDS
            if hasattr(source_tenant, name)
        },
    }

    data["vat_categories"] = [
        {"source_pk": obj.pk, **_serialize_simple_fields(obj)}
        for obj in VatCategory.objects.filter(tenant=source_tenant).order_by("pk")
    ]
    data["product_categories"] = [
        {"source_pk": obj.pk, **_serialize_simple_fields(obj)}
        for obj in ProductCategory.objects.filter(tenant=source_tenant).order_by("pk")
    ]
    data["recipe_categories"] = [
        {"source_pk": obj.pk, **_serialize_simple_fields(obj)}
        for obj in RecipeCategory.objects.filter(tenant=source_tenant).order_by("pk")
    ]
    data["ingredients"] = [
        {"source_pk": obj.pk, **_serialize_simple_fields(obj)}
        for obj in Ingredient.objects.filter(tenant=source_tenant).order_by("pk")
    ]

    # PriceCategory heeft self-ref source_category
    data["price_categories"] = [
        {
            "source_pk": obj.pk,
            "source_category_source_pk": obj.source_category_id,
            **_serialize_simple_fields(obj),
        }
        for obj in PriceCategory.objects.filter(tenant=source_tenant).order_by("pk")
    ]

    # Recipes (geen self-ref op Recipe zelf, compositions komen apart)
    data["recipes"] = [
        {
            "source_pk": obj.pk,
            "category_source_pk": obj.category_id,
            **_serialize_simple_fields(obj),
        }
        for obj in Recipe.objects.filter(tenant=source_tenant).order_by("pk")
    ]

    data["recipe_ingredients"] = [
        {
            "source_pk": obj.pk,
            "recipe_source_pk": obj.recipe_id,
            "ingredient_source_pk": obj.ingredient_id,
            **_serialize_simple_fields(obj),
        }
        for obj in RecipeIngredient.objects.filter(recipe__tenant=source_tenant).order_by("pk")
    ]

    data["recipe_compositions"] = [
        {
            "source_pk": obj.pk,
            "parent_recipe_source_pk": obj.parent_recipe_id,
            "child_recipe_source_pk": obj.child_recipe_id,
            **_serialize_simple_fields(obj),
        }
        for obj in RecipeComposition.objects.filter(parent_recipe__tenant=source_tenant).order_by(
            "pk"
        )
    ]

    data["preparation_steps"] = [
        {
            "source_pk": obj.pk,
            "recipe_source_pk": obj.recipe_id,
            **_serialize_simple_fields(obj),
        }
        for obj in PreparationStep.objects.filter(recipe__tenant=source_tenant).order_by("pk")
    ]

    # Products met FKs en M2M
    data["products"] = [
        {
            "source_pk": obj.pk,
            "vat_category_source_pk": obj.vat_category_id,
            "parent_source_pk": obj.parent_id,
            "recipe_source_pk": obj.recipe_id,
            "category_source_pks": list(obj.categories.values_list("pk", flat=True)),
            **_serialize_simple_fields(obj, extra_skip=frozenset({"recipe_synced_at"})),
        }
        for obj in Product.objects.filter(tenant=source_tenant)
        .prefetch_related("categories")
        .order_by("pk")
    ]

    data["product_prices"] = [
        {
            "source_pk": obj.pk,
            "product_source_pk": obj.product_id,
            "category_source_pk": obj.category_id,
            **_serialize_simple_fields(obj),
        }
        for obj in ProductPrice.objects.filter(product__tenant=source_tenant).order_by("pk")
    ]

    # Keuzelijsten (ADR-0025): lijsten, koppelingen en keuzes; bestellingen gaan nooit mee.
    data["keuzelijsten"] = [
        {"source_pk": obj.pk, **_serialize_simple_fields(obj)}
        for obj in Keuzelijst.objects.for_tenant(source_tenant).order_by("pk")
    ]
    data["product_keuzelijsten"] = [
        {
            "source_pk": obj.pk,
            "product_source_pk": obj.product_id,
            "lijst_source_pk": obj.lijst_id,
            **_serialize_simple_fields(obj),
        }
        for obj in ProductKeuzelijst.objects.for_tenant(source_tenant).order_by("pk")
    ]
    data["product_options"] = [
        {
            "source_pk": obj.pk,
            "product_source_pk": obj.product_id,
            "lijst_source_pk": obj.lijst_id,
            **_serialize_simple_fields(obj),
        }
        for obj in ProductOption.objects.filter(lijst__tenant=source_tenant).order_by("pk")
    ]

    # Branding
    data["showcase_cards"] = [
        {"source_pk": obj.pk, **_serialize_simple_fields(obj)}
        for obj in ShowcaseCard.objects.filter(tenant=source_tenant).order_by("pk")
    ]

    bk = BrandKit.objects.filter(tenant=source_tenant).first()
    data["brand_kit"] = _serialize_simple_fields(bk) if bk else None

    bs = BakerySettings.objects.filter(tenant=source_tenant).first()
    data["bakery_settings"] = _serialize_simple_fields(bs) if bs else None

    data["image_paths"] = _collect_image_paths(source_tenant)

    return data


def _collect_image_paths(source_tenant: Tenant) -> list[str]:
    """Verzamel alle image file paden voor de rsync stap."""
    paths: list[str] = []
    for product in Product.objects.filter(tenant=source_tenant):
        if product.image:
            paths.append(product.image.name)
        if product.image_secondary:
            paths.append(product.image_secondary.name)
    for card in ShowcaseCard.objects.filter(tenant=source_tenant):
        if card.image:
            paths.append(card.image.name)
    bk = BrandKit.objects.filter(tenant=source_tenant).first()
    if bk:
        for field_name in (
            "logo",
            "favicon",
            "apple_touch_icon",
            "hero_image",
            "about_image",
            "welcome_image",
            "packbon_logo",
        ):
            f = getattr(bk, field_name, None)
            if f:
                paths.append(f.name)
    bs = BakerySettings.objects.filter(tenant=source_tenant).first()
    if bs and bs.logo:
        paths.append(bs.logo.name)
    return sorted(set(paths))

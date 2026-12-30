"""Productpool voor demobestellingen: welke producten mogen in een demo-order.

Gebruikt door ``build_demo_order_context`` (``seed_demo_data`` en ``refresh_demo_orders``).

Een product doet mee als het actief is, geen verzend-, boeking- of digitaal product is,
niet gearchiveerd en niet uit de productie gehouden, en als het in de seedlijst staat
(``products_config``) of een recept heeft. De seedlijst bepaalt alleen nog categorie en
gewicht van de producten die erin staan. Zo krijgt een demo die een kopie is van een echte
bakkerij (andere productnamen) ook bestellingen en productie, en komt een uitgezet product
nooit meer in een nieuwe demo-order.
"""

from __future__ import annotations

from typing import Any

from core.models import Tenant
from products.models import Product

PoolItem = tuple[list[Product], str, str]


def _orderable_parents(tenant: Tenant) -> list[Product]:
    return list(
        Product.objects.filter(
            tenant=tenant,
            parent__isnull=True,
            is_active=True,
            is_archived=False,
            is_shipping_fee=False,
            is_boeking=False,
            is_digitaal=False,
            exclude_from_production=False,
        )
        .prefetch_related("categories")
        .order_by("pk")
    )


def _active_children(tenant: Tenant) -> dict[int, list[Product]]:
    children: dict[int, list[Product]] = {}
    for child in Product.objects.filter(
        tenant=tenant, parent__isnull=False, is_active=True
    ).order_by("pk"):
        assert child.parent_id is not None
        children.setdefault(child.parent_id, []).append(child)
    return children


def build_product_pool(
    tenant: Tenant,
    products_config: dict[str, list[dict[str, Any]]],
    category_weights: dict[str, int],
) -> tuple[list[PoolItem], list[int]]:
    """Pool van (bestelbare producten, categorie-slug, parent-slug) met gewichten."""
    config_by_name: dict[str, tuple[str, str]] = {}
    for cat_slug, product_list in products_config.items():
        for prod_def in product_list:
            config_by_name.setdefault(prod_def["name"], (cat_slug, prod_def["slug"]))

    children_by_parent = _active_children(tenant)
    pool: list[PoolItem] = []
    weights: list[int] = []
    for parent in _orderable_parents(tenant):
        config = config_by_name.get(parent.name)
        if config is None and parent.recipe_id is None:
            continue
        if config is not None:
            cat_slug, parent_slug = config
        else:
            first_category = next(iter(parent.categories.all()), None)
            cat_slug = first_category.slug if first_category else ""
            parent_slug = parent.slug or f"product-{parent.pk}"
        orderable = children_by_parent.get(parent.pk) or [parent]
        pool.append((orderable, cat_slug, parent_slug))
        weights.append(category_weights.get(cat_slug, 1))
    return pool, weights

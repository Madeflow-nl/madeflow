from __future__ import annotations

from typing import Any

from django.db.models import Max, Q

from alerts.models import Alert
from alerts.services import AlertService
from core.models import Tenant
from products.models import Product
from recipes.models import Recipe, RecipeComposition, RecipeIngredient


def check_stale_products(recipe: Recipe, sinds: Any = None) -> list[Product]:
    """Return products linked to this recipe that are out-of-sync.

    A product is stale when:
    - recipe_synced_at is NULL (linked but never synced), OR
    - recipe_synced_at < recipe.updated_at (recipe changed after last sync), OR
    - recipe_synced_at < max ingredient.updated_at (ingredient changed after last sync)
    """
    # Ook de subrecepten, tot op elk niveau: een allergeen in het voordeeg hoort op het etiket van
    # het brood (koude blik 9453906d4, middel 4).
    onder = _onderliggende_recepten(recipe)
    max_ingredient_updated = RecipeIngredient.objects.filter(
        recipe_id__in=onder | {recipe.pk}
    ).aggregate(latest=Max("ingredient__updated_at"))["latest"]

    stale_q = Q(recipe_synced_at__isnull=True) | Q(recipe_synced_at__lt=recipe.updated_at)
    if onder:
        max_sub_updated = Recipe.objects.filter(pk__in=onder, tenant_id=recipe.tenant_id).aggregate(
            latest=Max("updated_at")
        )["latest"]
        if max_sub_updated is not None:
            stale_q = stale_q | Q(recipe_synced_at__lt=max_sub_updated)
    # *sinds*: een recept dat dit recept gebruikt (variant, brood met dit voordeeg) is zelf niet
    # gewijzigd, maar zijn allergenen wel als hier een versie in gebruik ging (bakkersproef
    # 9 dec 2026: notenmix in de basis, de variant bleef zonder Noten).
    if sinds is not None:
        stale_q = stale_q | Q(recipe_synced_at__lt=sinds)
    if max_ingredient_updated is not None:
        stale_q = stale_q | Q(recipe_synced_at__lt=max_ingredient_updated)

    # tenant-unscoped: gescoopt via recipe-FK (recipe is tenant-bound)
    return list(Product.objects.filter(recipe=recipe).filter(stale_q))


def _onderliggende_recepten(recipe: Recipe) -> set[int]:
    """De ids van alle subrecepten van *recipe*, ook genest (één query per niveau)."""
    gezien: set[int] = set()
    rand: set[int] = {recipe.pk}
    while rand:
        ids = set(
            RecipeComposition.objects.filter(
                parent_recipe_id__in=rand, child_recipe__tenant_id=recipe.tenant_id
            ).values_list("child_recipe_id", flat=True)
        )
        rand = ids - gezien - {recipe.pk}
        gezien |= rand
    return gezien


def meld_verouderde_producten(recipe: Recipe, tenant: Tenant, sinds: Any = None) -> None:
    """Na een wijziging: een melding voor producten waarvan etiket en webshop achterlopen.

    Ook de producten van elk recept dat dit recept gebruikt, op elk niveau, en ook na gewoon
    opslaan van een live recept (koude blik 9453906d4, middel 4). *sinds*: zie
    ``check_stale_products`` (in gebruik nemen).
    """
    from recipes.services.recept_subrecept import alle_gebruikers_van
    from recipes.services.sync_products import allergenen_bijwerken

    # Een nieuw allergeen staat meteen op etiket en webshop (besluit productowner 10 dec 2026, "1a");
    # de melding blijft voor ingrediëntentekst, voeding en een allergeen dat eraf ging.
    allergenen_bijwerken(recipe)
    stale = check_stale_products(recipe)
    if stale:
        create_stale_alerts(recipe, stale, tenant)
    for gebruiker in alle_gebruikers_van(recipe):
        stale = check_stale_products(gebruiker, sinds=sinds)
        if stale:
            create_stale_alerts(gebruiker, stale, tenant)


def create_stale_alerts(recipe: Recipe, stale_products: list[Product], tenant: Tenant) -> int:
    """Create a single alert per recipe change (not per product).

    Deduplication: skip if an unread alert already exists for this recipe.
    Returns the number of alerts created (0 or 1).
    """
    if not stale_products:
        return 0

    # Check for existing unread alert for this recipe
    already_exists = Alert.objects.filter(
        tenant=tenant,
        related_object_type="recipe",
        related_object_id=recipe.pk,
        is_read=False,
    ).exists()

    if already_exists:
        return 0

    count = len(stale_products)
    AlertService.create(
        tenant=tenant,
        alert_type="recipe_changed",
        title=f"Recept '{recipe.name}' is gewijzigd",
        message=f"{count} product(en) gebruiken dit recept en zijn niet bijgewerkt",
        link="/products/",
        related_object_type="recipe",
        related_object_id=recipe.pk,
    )
    return 1

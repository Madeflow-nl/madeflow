"""
Views for recipe list page.
"""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Count
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_GET, require_POST

from core.allergen_labels import allergeen_label
from core.constants import EU_ALLERGEN_CODES, EU_ALLERGEN_HINTS
from core.mixins import role_required
from core.models import TenantStaff
from recipes.constants import IngredientCategory
from recipes.fun_facts import get_random_fun_fact
from recipes.models import Ingredient, Recipe, RecipeCategory, RecipeIngredient
from recipes.services.getal_tonen import gewicht_tekst, gram_tonen


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@require_GET
def recipe_list(request: HttpRequest) -> HttpResponse:
    """
    List all recipes for the current tenant.

    Active recipes are serialized to JSON for Alpine.js client-side rendering.
    Archived recipes use server-side rendering.

    Query params:
    - archived=1: Show archived recipes instead of active ones
    """
    from django.utils.formats import date_format

    tenant = request.tenant  # type: ignore[attr-defined]
    show_archived = request.GET.get("archived") == "1"

    recipes = (
        Recipe.objects.filter(tenant=tenant, is_active=not show_archived)
        .select_related("category")
        .prefetch_related("products")
        .annotate(
            component_count=Count("components", distinct=True),
            ingredient_count=Count("recipe_ingredients", distinct=True),
            used_in_count=Count("used_in", distinct=True),
        )
        .order_by("category__display_order", "-updated_at")
    )

    active_count = Recipe.objects.filter(tenant=tenant, is_active=True).count()
    archived_count = Recipe.objects.filter(tenant=tenant, is_active=False).count()

    # Allergen completeness per recipe (bulk query to avoid N+1)
    recipe_ids = [r.id for r in recipes]
    completeness_map: dict[int, dict[str, int]] = {}
    if recipe_ids:
        ri_data = (
            RecipeIngredient.objects.filter(recipe_id__in=recipe_ids)
            .select_related("ingredient")
            .values_list("recipe_id", "ingredient__allergens", "ingredient__allergen_free")
        )
        for recipe_id, allergens, allergen_free in ri_data:
            if recipe_id not in completeness_map:
                completeness_map[recipe_id] = {"total": 0, "with_allergens": 0}
            completeness_map[recipe_id]["total"] += 1
            if allergens or allergen_free:
                completeness_map[recipe_id]["with_allergens"] += 1

    # Serialize recipes for Alpine.js (passed through json_script in template)
    recipes_data = [
        {
            "id": r.id,
            "name": r.name,
            "category_name": r.category.name if r.category else None,
            "category_color": r.category.color if r.category else None,
            "product_name": next(
                (p.name for p in r.products.all() if p.is_active),
                None,
            ),
            # De opbrengst is de batch (R16g), niet het stuksgewicht van het recept.
            # Op 0,01 g zoals het scherm (batch_g bewaard op 0,0001 g; de productowner 9 dec "1a").
            "yield_qty": str(gram_tonen(r.batch_g)) if r.batch_g else None,
            # Zoals het scherm: "20,600 kg" (klikproef 9 dec, de productowner "4a"; stond "20600.00g").
            "yield_tekst": gewicht_tekst(r.batch_g) if r.batch_g else None,
            "ingredient_count": r.ingredient_count,
            "component_count": r.component_count,
            "used_in_count": r.used_in_count,
            "updated_at": date_format(r.updated_at, "d M"),
            "is_active": r.is_active,
            "allergen_total": completeness_map.get(r.id, {}).get("total", 0),
            "allergen_complete": completeness_map.get(r.id, {}).get("with_allergens", 0),
        }
        for r in recipes
    ]

    linked_count = sum(1 for r in recipes if any(p.is_active for p in r.products.all()))
    tab_counts = {
        "all": active_count,
        "linked": linked_count,
        "archived": archived_count,
    }

    categories = RecipeCategory.objects.filter(tenant=tenant).order_by("display_order", "name")

    categories_data = [{"id": c.id, "name": c.name, "color": c.color} for c in categories]

    return render(
        request,
        "recipes/recipe_list.html",
        {
            "recipes": recipes,
            "recipes_data": recipes_data,
            "categories_data": categories_data,
            "tab_counts": tab_counts,
            "categories": categories,
            "show_archived": show_archived,
            "default_production_loss": str(tenant.default_production_loss),
            "default_bake_loss": str(tenant.default_bake_loss),
            "fun_fact": get_random_fun_fact(),
        },
    )


def _heeft_aandacht_nodig(ingredient: Ingredient) -> bool:
    """Aandacht nodig: allergenen leeg of onbevestigd, of geen prijs.

    Voedingswaarden tellen niet mee: die staan als rustige grijze tekst in de rij
    (proef als Ruben 6 dec 2026, M5; de productowner 7 dec, keuze b).
    """
    return bool(
        (not ingredient.allergens and not ingredient.allergen_free)
        or ingredient.cost_per_kg is None
        or ingredient.allergenen_onbevestigd
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@require_GET
def ingredient_list_page(request: HttpRequest) -> HttpResponse:
    """
    List all ingredients for the current tenant with inline editing.

    Ingredients are serialized to JSON for Alpine.js client-side rendering
    with allergen pills, cost editing, and completeness scoring.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    ingredients = (
        Ingredient.objects.filter(tenant=tenant, is_active=True)
        .annotate(usage_count=Count("recipe_usages"))
        .order_by("name")
    )

    from recipes.nutrition_data import NUTRITION_FIELDS

    def _nutrition_complete(ing: Ingredient) -> bool:
        return all(getattr(ing, f) is not None for f in NUTRITION_FIELDS)

    # Completeness stats
    total = ingredients.count()
    allergen_complete = sum(1 for i in ingredients if i.allergens or i.allergen_free)
    # cost_per_kg: None = nooit ingevuld (incompleet), 0 = bewust gratis (compleet). Truthiness
    # zou een geldige 0 (bv. water) als "geen prijs" markeren - daarom expliciet `is None`.
    cost_complete = sum(1 for i in ingredients if i.cost_per_kg is not None)
    nutrition_complete = sum(1 for i in ingredients if _nutrition_complete(i))

    # Tab counts: aandacht nodig = in gebruik en allergenen of prijs ontbreken (_heeft_aandacht_nodig)
    # Onbevestigde allergenen tellen ook zonder recept (bakkersproef 10 dec 2026, oranje): een
    # nieuw ingrediënt op "Nog bevestigen" hoort hier meteen.
    needs_attention = sum(
        1
        for i in ingredients
        if i.allergenen_onbevestigd or (i.usage_count > 0 and _heeft_aandacht_nodig(i))
    )
    archived_count = Ingredient.objects.filter(tenant=tenant, is_active=False).count()

    ingredients_data = [
        {
            "id": i.id,
            "name": i.name,
            "category": i.category,
            "allergens": i.allergens,
            "allergen_free": i.allergen_free,
            "allergens_unconfirmed": i.allergenen_onbevestigd,
            "cost_per_kg": str(i.cost_per_kg) if i.cost_per_kg is not None else None,
            "usage_count": i.usage_count,
            "nutrition_complete": _nutrition_complete(i),
        }
        for i in ingredients
    ]

    # Archived ingredients for "Gearchiveerd" tab
    archived_ingredients = (
        Ingredient.objects.filter(tenant=tenant, is_active=False)
        .annotate(usage_count=Count("recipe_usages"))
        .order_by("name")
    )
    archived_ingredients_data = [
        {
            "id": i.id,
            "name": i.name,
            "category": i.category,
            "allergens": i.allergens,
            "allergen_free": i.allergen_free,
            "cost_per_kg": str(i.cost_per_kg) if i.cost_per_kg is not None else None,
            "usage_count": i.usage_count,
            "nutrition_complete": _nutrition_complete(i),
        }
        for i in archived_ingredients
    ]

    allergens_data = [{"code": code, "label": allergeen_label(code)} for code in EU_ALLERGEN_CODES]

    allergen_hints_data = {code: list(terms) for code, terms in EU_ALLERGEN_HINTS.items()}

    # Alleen de weergave volgt de taal; de modelkeuzes blijven Nederlandse tekst (geen migratie).
    category_labels = {
        IngredientCategory.BLOEM: gettext_lazy("Bloem/Meel"),
        IngredientCategory.VLOEISTOF: gettext_lazy("Vloeistof"),
        IngredientCategory.VET: gettext_lazy("Vet"),
        IngredientCategory.ZOUT: gettext_lazy("Zout"),
        IngredientCategory.GIST_DESEM: gettext_lazy("Gist/Desem"),
        IngredientCategory.OVERIG: gettext_lazy("Overig"),
    }
    category_choices_data = [
        {"value": c[0], "label": str(category_labels.get(c[0], c[1]))}
        for c in IngredientCategory.CHOICES
    ]

    return render(
        request,
        "recipes/ingredient_list.html",
        {
            "ingredients_data": ingredients_data,
            "archived_ingredients_data": archived_ingredients_data,
            "allergens_data": allergens_data,
            "allergen_hints_data": allergen_hints_data,
            "category_choices_data": category_choices_data,
            "total_count": total,
            "allergen_complete_count": allergen_complete,
            "cost_complete_count": cost_complete,
            "nutrition_complete_count": nutrition_complete,
            "needs_attention_count": needs_attention,
            "archived_count": archived_count,
        },
    )


@require_GET
def recipe_category_list_page(request: HttpRequest) -> HttpResponse:
    """Redirect oude /recipes/categorieen/ naar settings-tab receptcategorieen."""
    return redirect("core:settings_tab", tab="receptcategorieen")


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@require_POST
def recipe_delete(request: HttpRequest, pk: int) -> HttpResponse:
    """
    Archive a recipe (set is_active=False).

    POST /recipes/<pk>/delete/

    Note: "delete" is kept as the URL name for backwards compatibility,
    but this is now an archive operation (soft delete).
    """
    tenant = request.tenant  # type: ignore[attr-defined]

    recipe = get_object_or_404(
        Recipe,
        pk=pk,
        tenant=tenant,
        is_active=True,
    )

    # Archive the recipe (even if used by other recipes - just show a warning)
    recipe.is_active = False
    recipe.save(update_fields=["is_active", "updated_at"])

    messages.success(request, _('Recept "%(naam)s" is gearchiveerd.') % {"naam": recipe.name})
    return redirect("recipes:recipe_list")


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@require_POST
def recipe_restore(request: HttpRequest, pk: int) -> HttpResponse:
    """
    Restore an archived recipe (set is_active=True).

    POST /recipes/<pk>/restore/
    """
    tenant = request.tenant  # type: ignore[attr-defined]

    recipe = get_object_or_404(
        Recipe,
        pk=pk,
        tenant=tenant,
        is_active=False,
    )

    recipe.is_active = True
    recipe.save(update_fields=["is_active", "updated_at"])

    messages.success(request, _('Recept "%(naam)s" is teruggezet.') % {"naam": recipe.name})
    return redirect("recipes:recipe_list")

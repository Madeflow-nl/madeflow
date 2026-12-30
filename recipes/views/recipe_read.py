"""API views for recipe read operations (search, detail, usage, example)."""

from __future__ import annotations

from typing import Any

from django.contrib.auth.decorators import login_required
from django.db.models import Count, Exists, OuterRef, Q
from django.http import HttpRequest, JsonResponse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET
from django_ratelimit.decorators import ratelimit

from core.allergen_labels import allergeen_label
from core.mixins import role_required
from core.models import TenantStaff
from recipes.constants import ComponentRole
from recipes.forms import ReceptZoekForm
from recipes.models import (
    Recipe,
    RecipeComposition,
)
from recipes.models_versie import RecipeVersionStatus
from recipes.services.calc.bereken import (
    PROEFGEWICHT,
    Batch,
    bereken,
    heeft_batch,
)
from recipes.services.getal_tonen import als_float, als_tekst, gram_tonen, procent_tonen
from recipes.services.recept_eenheid import eenheden_van, eenheden_van_proef
from recipes.services.recipe_calc import (
    aggregate_recipe_allergens,
    generate_ingredient_declaration,
    nested_compositions_for_display,
)
from recipes.services.recipe_detail_context import recipe_detail_context
from recipes.services.sync_products import _build_ingredients_text
from recipes.services.variantgewicht import gewicht_voorstel


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="60/m", method="GET", block=True)  # type: ignore[untyped-decorator]
@require_GET
def recipe_search(request: HttpRequest) -> JsonResponse:
    """
    Search recipes by name.

    GET /recipes/api/recipes/?q=rogge        -> up to 10 matching recipes
    GET /recipes/api/recipes/?id=660         -> precies dat recept (ook als het inactief is)
    GET /recipes/api/recipes/                -> up to 100 active recipes (dropdown)

    Returns recipes with:
    - id, name, prep_time_hours
    - ingredient_count
    - used_in (count of active parent recipes)
    - has_ingredients (boolean)
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    query = request.GET.get("q", "").strip()

    filters = Q(tenant=tenant, is_active=True)
    zoek = ReceptZoekForm(request.GET)
    recept_id = zoek.cleaned_data["id"] if zoek.is_valid() else None
    if recept_id is not None:
        # Op id, niet op naam: de naamzoeker geeft maar 10 treffers, zodat "Opnieuw
        # synchroniseren" een recept met veel naamgenoten niet vond (Rozijnenbrood 172, 10 dec).
        filters = Q(tenant=tenant, pk=recept_id)
        query = ""
    elif query:
        filters &= Q(name__icontains=query)
    limit = 10 if query else 100

    qs = (
        # tenant-unscoped: tenant zit in filters-Q (regel 51)
        Recipe.objects.filter(filters)
        .annotate(
            # distinct: twee Counts in één query vermenigvuldigen elkaar anders (2 ingrediënten
            # x 9 keer gebruikt gaf "18 ing.", filmsessie 9 dec 2026).
            ingredient_count=Count("recipe_ingredients", distinct=True),
            usage_count=Count(
                "used_in",
                filter=Q(used_in__parent_recipe__is_active=True),
                distinct=True,
            ),
            is_variant=Exists(
                RecipeComposition.objects.filter(
                    parent_recipe=OuterRef("pk"),
                    role=ComponentRole.BASISDEEG,
                    percentage__isnull=True,
                    amount_grams__isnull=True,
                )
            ),
        )
        .select_related("tenant")
        .order_by("name")[:limit]
    )

    results: list[dict[str, Any]] = []
    for recipe in qs:
        # Allergen codes + labels for product sync
        allergen_data = aggregate_recipe_allergens(recipe)
        allergen_codes = [a["code"] for a in allergen_data["allergens"]]
        allergen_labels = [
            {"code": a["code"], "label": allergeen_label(a["code"])}
            for a in allergen_data["allergens"]
        ]

        # De declaratie die de synchroniseerknop in het productformulier overneemt: dezelfde functie
        # als "Sync nu" en ``leg_declaratie_vast``, anders herkent het product de knoptekst niet als
        # geschreven door MadeFlow en volgt hij het recept niet (declaratie 2a, fixronde E 10 dec).
        ingredients_text = _build_ingredients_text(recipe)

        results.append(
            {
                "id": recipe.id,
                "name": recipe.name,
                "prep_time_hours": recipe.prep_time_hours,
                "ingredient_count": recipe.ingredient_count,
                "used_in": recipe.usage_count,
                "has_ingredients": recipe.ingredient_count > 0,
                "allergens": allergen_codes,
                "allergen_labels": allergen_labels,
                "ingredients_text": ingredients_text,
                # Per stuk vraagt het productscherm bij koppelen het gewicht (productowner 9 dec, 1a).
                "batch_invoer": recipe.batch_invoer,
                **gewicht_voorstel(recipe),
            }
        )

    return JsonResponse(results, safe=False)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="30/m", method="GET", block=True)  # type: ignore[untyped-decorator]
@require_GET
def recipe_usage(request: HttpRequest, recipe_id: int) -> JsonResponse:
    """
    Get usage information for a recipe.

    GET /recipes/api/recipes/<id>/usage/
    GET /recipes/api/recipes/<id>/usage/?exclude_parent=<parent_id>

    Query params:
    - exclude_parent: Optional recipe ID to exclude from results

    Returns:
    - count: number of parent recipes using this child recipe
    - recipes: list of {id, name} for parent recipes
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    exclude_parent = request.GET.get("exclude_parent")

    # Check if recipe exists
    if not Recipe.objects.filter(pk=recipe_id, tenant=tenant).exists():
        return JsonResponse({"error": "Recipe not found"}, status=404)

    compositions = RecipeComposition.objects.filter(
        child_recipe_id=recipe_id,
        child_recipe__tenant=tenant,
        parent_recipe__tenant=tenant,
        parent_recipe__is_active=True,
    ).select_related("parent_recipe")

    if exclude_parent:
        compositions = compositions.exclude(parent_recipe_id=int(exclude_parent))

    recipes = [{"id": c.parent_recipe_id, "name": c.parent_recipe.name} for c in compositions]

    return JsonResponse(
        {
            "count": len(recipes),
            "recipes": recipes,
        }
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="60/m", method="GET", block=True)  # type: ignore[untyped-decorator]
@require_GET
def recipe_detail_api(request: HttpRequest, recipe_id: int) -> JsonResponse:
    """
    Get recipe details including ingredients and compositions.

    GET /recipes/api/recipes/<id>/

    Returns recipe with:
    - ingredients: array of recipe's own ingredients
    - components: array of linked recipes (voorbereiding, afwerking)
      with their child recipe details and ingredients
    """
    tenant = request.tenant  # type: ignore[attr-defined]

    try:
        recipe = recipe_detail_queryset().get(pk=recipe_id, tenant=tenant, is_active=True)
    except Recipe.DoesNotExist:
        return JsonResponse({"error": "Recipe not found"}, status=404)

    from recipes.serializers import VersieQuerySerializer

    query = VersieQuerySerializer(data=request.GET)
    if not query.is_valid():
        return JsonResponse({"error": "Not found"}, status=404)
    versie_id = query.validated_data.get("versie")
    if versie_id:
        return _versie_detail(recipe, tenant, versie_id)
    return JsonResponse(build_recipe_detail_payload(recipe, tenant))


def _versie_detail(recipe: Recipe, tenant: Any, versie_id: int) -> JsonResponse:
    """Het detail-antwoord in de stand van een versie of proef (ADR-0023, scherm B8).

    Zelfde vorm als het gewone antwoord, plus ``versie``; zo opent het scherm een proef precies
    zoals een recept. Uit de snapshot in het geheugen (``versie_lezen``, R14e). 404 als de
    schakelaar uit staat of de versie niet bij dit recept hoort.
    """
    from recipes.services.versie_lezen import versie_detail

    if not getattr(tenant, "receptversies_aan", False):
        return JsonResponse({"error": "Not found"}, status=404)
    versie = recipe.versions.filter(pk=versie_id).first()
    if versie is None:
        return JsonResponse({"error": "Not found"}, status=404)
    payload = versie_detail(recipe, tenant, versie)
    if versie.status in (RecipeVersionStatus.PROEF, RecipeVersionStatus.GEPLAND):
        # g of kg van de proef zelf (eindproef 9 dec, de productowner "1a"); de regels van subrecepten
        # staan daar ook in, dus niet die van het live subrecept erbij.
        payload["eenheden"] = eenheden_van_proef(versie)
        for comp in payload.get("components") or []:
            comp["eenheden"] = {**(comp.get("eenheden") or {}), "regels": {}}
    payload["versie"] = {
        "id": versie.pk,
        "nummer": versie.nummer,
        "status": versie.status,
        "naam": versie.naam,
        "bijgewerkt": versie.bijgewerkt.isoformat(),
    }
    return JsonResponse(payload)


def recipe_detail_queryset() -> Any:
    """Het prefetch-patroon van het detail-antwoord (gedeeld met de detail-pagina)."""
    # tenant-unscoped: luie querysetfabriek; recipe_detail_api evalueert met get(pk=..., tenant=tenant, is_active=True).
    return Recipe.objects.prefetch_related(
        "recipe_ingredients__ingredient",
        "components__child_recipe__recipe_ingredients__ingredient",
        "preparation_steps",
        "components__child_recipe__preparation_steps",
    )


def _ingredient_dict(ri: Any) -> dict[str, Any]:
    """Eén ingrediëntregel van het detail-antwoord (eigen én child-regels)."""
    return {
        "regel_id": ri.id,
        "name": ri.ingredient.name,
        "ingredient_id": ri.ingredient.id,
        "percentage": als_float(procent_tonen(ri.percentage)),
        "amount_grams": als_float(gram_tonen(ri.amount_grams)),
        "input_mode": ri.input_mode,
        "is_flour": ri.is_flour,
        "is_weekwater": ri.is_weekwater,
        "category": ri.ingredient.category,
        "allergens": ri.ingredient.allergens,
        "allergen_free": ri.ingredient.allergen_free,
        "cost_per_kg": (
            str(ri.ingredient.cost_per_kg) if ri.ingredient.cost_per_kg is not None else None
        ),
    }


def _step_dicts(steps: Any) -> list[dict[str, Any]]:
    """Bereidingsstappen zoals het detail-antwoord ze serialiseert."""
    return [
        {
            "id": step.id,
            "instruction": step.instruction,
            "duration_minutes": step.duration_minutes,
            "temperature": step.temperature,
            "display_order": step.display_order,
        }
        for step in steps
    ]


def _component_dicts(recipe: Recipe, tenant: Any) -> list[dict[str, Any]]:
    """Directe subrecepten (composities) van het detail-antwoord.

    ``used_in_count`` = in hoeveel actieve recepten van deze tenant het
    subrecept als component zit (slot-regel: >= 2 is gedeeld, inhoud
    read-only op het detail-scherm). Eén flat query, onafhankelijk van
    het aantal componenten.
    """
    compositions = list(recipe.components.order_by("display_order"))
    child_ids = [comp.child_recipe_id for comp in compositions]
    usage: dict[int, int] = {}
    if child_ids:
        rows = (
            RecipeComposition.objects.filter(
                child_recipe_id__in=child_ids,
                parent_recipe__tenant=tenant,
                parent_recipe__is_active=True,
            )
            .values("child_recipe_id")
            .annotate(n=Count("parent_recipe_id", distinct=True))
        )
        usage = {row["child_recipe_id"]: row["n"] for row in rows}

    components = []
    for comp in compositions:
        child = comp.child_recipe
        components.append(
            {
                "koppel_id": comp.id,
                "child_recipe_id": child.id,
                "child_recipe_name": child.name,
                "used_in_count": usage.get(child.id, 0),
                "role": comp.role,
                "is_main_dough_ingredient": comp.is_main_dough_ingredient,
                "display_order": comp.display_order,
                "amount_grams": als_float(gram_tonen(comp.amount_grams)),
                "percentage": als_float(procent_tonen(comp.percentage)),
                "prep_time_hours": child.prep_time_hours,
                "ingredients": [
                    _ingredient_dict(ri)
                    for ri in child.recipe_ingredients.order_by("display_order")
                ],
                "preparation_steps": _step_dicts(child.preparation_steps.all()),
                # g of kg van het subrecept zelf: een regel ervan bewaart het scherm daar
                # (eenheid.js, koude blik 9 dec 2026).
                "eenheden": eenheden_van(child),
            }
        )
    return components


def nested_dicts(genest: list[Any]) -> list[dict[str, Any]]:
    """Diepere nesting (depth > 0), grammen schaal-consistent met de engine."""
    return [
        {
            "recipe_id": nested.recipe_id,
            "recipe_name": nested.recipe_name,
            "parent_recipe_id": nested.parent_recipe_id,
            "depth": nested.depth,
            "via": nested.via,
            "prep_time_hours": nested.prep_time_hours,
            "ingredients": nested.ingredients,
            "percentage": nested.composition_percentage,
        }
        for nested in genest
        if nested.depth > 0
    ]


def _hydration_and_declaration(
    recipe: Recipe, standen: Any = None
) -> tuple[dict[str, Any], str | None]:
    """Hydratatie-blok + ingrediëntendeclaratie op het proefgewicht via ``bereken`` (fail-safe leeg)."""
    try:
        calc_result = bereken(recipe, Batch(PROEFGEWICHT), standen)
    except ValueError:
        return {}, None

    hydration_data = {
        "total_hydration": (
            float(calc_result.total_hydration) if calc_result.total_hydration is not None else None
        ),
        "component_hydration": [
            {
                "recipe_name": comp.recipe_name,
                "recipe_id": comp.recipe_id,
                "role": comp.role,
                "hydration": (float(comp.hydration) if comp.hydration is not None else None),
            }
            for comp in calc_result.components
        ],
    }
    ingredient_declaration = None
    if heeft_batch(recipe, standen):
        ingredient_declaration = generate_ingredient_declaration(recipe, calc_result)
    return hydration_data, ingredient_declaration


def build_recipe_detail_payload(recipe: Recipe, tenant: Any) -> dict[str, Any]:
    """Het detail-antwoord als dict (single source voor API en detail-pagina; een versie of
    proef: ``versie_lezen``, zelfde vorm)."""
    return {
        **receptvelden(recipe),
        "ingredients": [
            _ingredient_dict(ri) for ri in recipe.recipe_ingredients.order_by("display_order")
        ],
        "components": _component_dicts(recipe, tenant),
        "nested_compositions": nested_dicts(nested_compositions_for_display(recipe)),
        "preparation_steps": _step_dicts(recipe.preparation_steps.all()),
        **zijpaneel(recipe, tenant),
    }


def receptvelden(recipe: Recipe) -> dict[str, Any]:
    """De velden van het recept zelf in het detail-antwoord (ook voor een versie, R14e)."""
    return {
        "id": recipe.id,
        "name": recipe.name,
        "category": recipe.category.name if recipe.category else None,
        "category_id": recipe.category_id,
        "category_color": recipe.category.color if recipe.category else None,
        "prep_time_hours": recipe.prep_time_hours,
        # Alleen voor de JS-rekenbestanden van het receptscherm (``load.js``, ``index.js``): weg in R9.
        "final_weight": str(recipe.final_weight) if recipe.final_weight else None,
        # De batch (R16h): de opbrengst in de snelle weergave van de receptenlijst.
        # Op 0,01 g zoals het scherm (bewaard op 0,0001 g; de productowner 9 dec "1a").
        "batch_g": str(gram_tonen(recipe.batch_g)) if recipe.batch_g is not None else None,
        # `is not None`: een expliciete 0 is een echte override (anders rekent het scherm met
        # de cascade waar de engine met 0 rekent).
        "production_loss": (
            str(recipe.production_loss) if recipe.production_loss is not None else None
        ),
        "bake_loss": str(recipe.bake_loss) if recipe.bake_loss is not None else None,
        "default_quantity": recipe.default_quantity,
        "eenheden": eenheden_van(recipe),
        "input_mode": recipe.input_mode,
        "houd_voorraad": recipe.houd_voorraad,
        "uitgang": recipe.uitgang,
        "batch_invoer": recipe.batch_invoer,
        "updated_at": recipe.updated_at.isoformat(),
    }


def zijpaneel(
    recipe: Recipe, tenant: Any, standen: Any = None, lezer: Any = None
) -> dict[str, Any]:
    """Zijpaneel (allergenen, used_in, producten, kostprijs) en berekening van het detail-antwoord;
    voor een versie op haar standen (R14e)."""
    detail_context = recipe_detail_context(recipe, tenant, standen, lezer)
    hydration_data, ingredient_declaration = _hydration_and_declaration(recipe, standen)
    return {
        "aggregated_allergens": detail_context["aggregated_allergens"],
        "allergen_missing_ingredients": detail_context["allergen_missing_ingredients"],
        "declaratie_mist": detail_context["declaratie_mist"],
        "ingredients_aanvullen": detail_context["ingredients_aanvullen"],
        "ingredient_declaration": ingredient_declaration,
        "hydration": hydration_data,
        "linked_products": detail_context["linked_products"],
        "used_in": detail_context["used_in"],
        "cost_summary": detail_context["cost_summary"],
        "hydration_summary": detail_context["hydration_summary"],
        # Receptversies (ADR-0023): het scherm toont versielijst en proef-modus alleen als aan.
        "receptversies_aan": bool(getattr(tenant, "receptversies_aan", False)),
    }


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="10/m", method="GET", block=True)  # type: ignore[untyped-decorator]
@require_GET
def example_recipe(request: HttpRequest) -> JsonResponse:
    """
    Get the Liberté example recipe for onboarding.

    GET /recipes/api/example/

    Returns the Liberté recipe formatted as wizard session data.
    """
    tenant = request.tenant  # type: ignore[attr-defined]

    # Find Liberté recipe
    recipe = (
        Recipe.objects.filter(tenant=tenant, name__iexact="Liberté")
        .prefetch_related(
            "components__child_recipe__recipe_ingredients__ingredient",
            "recipe_ingredients__ingredient",
        )
        .first()
    )

    if not recipe:
        return JsonResponse({"error": "Example recipe not found"}, status=404)

    # Format as wizard data
    components = []
    for comp in recipe.components.order_by("display_order"):
        child = comp.child_recipe
        ingredients = []
        for ri in child.recipe_ingredients.order_by("display_order"):
            ingredients.append(
                {
                    "ingredient_name": ri.ingredient.name,
                    "percentage": als_tekst(procent_tonen(ri.percentage)),
                    "amount_grams": als_tekst(gram_tonen(ri.amount_grams)),
                    "input_mode": ri.input_mode,
                    "is_flour": ri.is_flour,
                }
            )
        components.append(
            {
                "child_recipe_id": child.id,
                "child_recipe_name": child.name,
                "role": comp.role,
                "is_main_dough_ingredient": comp.is_main_dough_ingredient,
                "display_order": comp.display_order,
                "prep_time_hours": child.prep_time_hours,
                "ingredients": ingredients,
            }
        )

    return JsonResponse(
        {
            "id": recipe.id,
            "name": recipe.name,
            "batch_g": str(recipe.batch_g) if recipe.batch_g else None,
            "production_loss": (str(recipe.production_loss) if recipe.production_loss else None),
            "bake_loss": str(recipe.bake_loss) if recipe.bake_loss else None,
            "components": components,
        }
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="60/m", method="GET", block=True)  # type: ignore[untyped-decorator]
@require_GET
def recipe_allergen_status_api(request: HttpRequest, recipe_id: int) -> JsonResponse:
    """De ingredienten (recept + subrecepten) die nog allergeen-controle missen.

    GET /recipes/api/recipes/<id>/allergen-status/

    Voedt het in-context oplos-paneel bij het allergenen-vinkje in de receptenlijst:
    per regel `id` + `name`. Tenant-gescopt.
    """
    from recipes.services.recipe_allergens import unconfirmed_allergen_ingredients

    tenant = request.tenant  # type: ignore[attr-defined]

    try:
        recipe = Recipe.objects.get(pk=recipe_id, tenant=tenant)
    except Recipe.DoesNotExist:
        return JsonResponse({"error": _("Recept niet gevonden")}, status=404)

    return JsonResponse(
        {"recipe_id": recipe.id, "unconfirmed": unconfirmed_allergen_ingredients(recipe)}
    )

"""Recept-detail-pagina (1 scherm): kale shell-render.

De view levert alleen het recept (voor titel/subtitel en de 404-gate) en de
detail-config voor de Alpine-component; alle data komt client-side uit de
detail-API en het calculate-endpoint. Het server-side sectie-bouwwerk uit
Fase 1 (COMMIT_2/3) is in Fase 2 verwijderd: de UI las het nooit, waardoor
elke page-GET het zware payload-werk (allergenen-recursie + engine-calc)
dubbel deed. Visueel anker: ``docs/mockups/recept-detail-1-scherm.html`` (v4).
"""

from __future__ import annotations

from typing import Any

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.utils.translation import gettext
from django.views.decorators.http import require_GET

from core.constants import EU_ALLERGEN_LABELS
from core.mixins import role_required
from core.models import TenantStaff
from recipes.models import Recipe, RecipeComposition
from recipes.services.recept_afdruk import afdruk_stijl


def _voordeeg_zonder_getal(recipe: Recipe | None) -> list[str]:
    if recipe is None:
        return []
    return list(
        RecipeComposition.objects.filter(parent_recipe=recipe, rekenwijze="pct", percentage=0)
        .order_by("display_order", "pk")
        .values_list("child_recipe__name", flat=True)
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@require_GET
def recipe_detail_page(request: HttpRequest, recipe_id: int | None = None) -> HttpResponse:
    """Render de detail-shell; de component laadt de data via de API."""
    tenant = request.tenant  # type: ignore[attr-defined]

    recipe: Recipe | None = None
    if recipe_id is not None:
        recipe = get_object_or_404(
            Recipe.objects.select_related("category"),
            pk=recipe_id,
            tenant=tenant,
            is_active=True,
        )

    context: dict[str, Any] = {
        "recipe": recipe,
        # Vorm 1b (R7c): een voordeeg dat bij de omzetting 0 % kreeg, omdat het niets woog.
        "voordeeg_zonder_getal": _voordeeg_zonder_getal(recipe),
        "detail_config": {
            "recipe_id": recipe_id,
            "default_production_loss": float(tenant.default_production_loss),
            "default_bake_loss": float(tenant.default_bake_loss),
            "default_input_mode": tenant.default_input_mode,
            # Gevolgkader (R5): allergeencodes per regel als naam in de taal van de pagina.
            "allergeen_namen": {code: gettext(label) for code, label in EU_ALLERGEN_LABELS.items()},
            # Recept printen in de stijl van werkvel en pakbon (productowner 9 dec, "1a"): naam, logo, kleuren.
            "afdruk": afdruk_stijl(tenant),
        },
    }
    return render(request, "recipes/detail.html", context)

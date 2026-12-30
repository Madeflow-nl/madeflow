"""API view for recipe creation.

Split uit het voormalige recipe_crud.py per CLAUDE.md file-size rule.
"""

from __future__ import annotations

import json
from typing import Any

from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_http_methods
from django_ratelimit.decorators import ratelimit

from core.logging import get_logger
from core.mixins import role_required
from core.models import TenantStaff
from core.services.activity_log import log_activity
from recipes.models import Recipe
from recipes.services.getal_tonen import gram_tonen
from recipes.services.recept_aanmaken import maak_recept, maak_uit_lijst
from recipes.services.recipe_create import CircularReferenceError, RecipeNestingTooDeepError
from recipes.views.utils import first_serializer_error

logger = get_logger(__name__)


def lijst_body(data: Any) -> tuple[dict[str, Any], JsonResponse | None]:
    """De body ``{"wijzigingen", "kop"}`` van een nieuw recept, gevalideerd; bij een fout het
    antwoord (400)."""
    from recipes.serializers import WijzigingenSerializer

    lijst = WijzigingenSerializer(data=data)
    if not lijst.is_valid():
        return {}, JsonResponse({"error": first_serializer_error(lijst.errors)}, status=400)
    return lijst.validated_data, None


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="10/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_http_methods(["POST"])
def recipe_create_api(request: HttpRequest) -> JsonResponse:
    """Create a new recipe.

    POST /recipes/api/recipes/create/
    """
    from recipes.serializers import RecipeCreateSerializer

    tenant = request.tenant  # type: ignore[attr-defined]

    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    try:
        if isinstance(data, dict) and "wijzigingen" in data:
            # Het scherm (O4): een leeg recept en daarna de lijst en de kop door de gewone weg
            # (sla_getypt_op, regel "leeg vel"), in één transactie (wortel W2, 10 dec 2026).
            vd, fout = lijst_body(data)
            if fout is not None:
                return fout
            with transaction.atomic():
                recipe = maak_uit_lijst(
                    tenant, vd["wijzigingen"], dict(vd["kop"]), actor=request.user, request=request
                )
        else:
            # De oude invoer: "+ Subrecept > Maak aan" (leeg_subrecept) en wie nog regels stuurt.
            serializer = RecipeCreateSerializer(data=data)
            if not serializer.is_valid():
                first_error = first_serializer_error(serializer.errors)
                return JsonResponse({"error": first_error}, status=400)
            with transaction.atomic():
                recipe = maak_recept(tenant, serializer.validated_data)
    except ValidationError as e:
        return JsonResponse({"error": " ".join(e.messages)}, status=400)
    except (CircularReferenceError, RecipeNestingTooDeepError) as e:
        return JsonResponse({"error": str(e)}, status=400)
    except Recipe.DoesNotExist:
        return JsonResponse({"error": "Referenced recipe not found"}, status=400)

    log_activity(
        tenant=tenant,
        actor=request.user,
        action="recipe_created",
        target_type="recipe",
        target_id=recipe.pk,
        target_label=recipe.name,
        request=request,
    )

    return JsonResponse(
        {
            "id": recipe.id,
            "name": recipe.name,
            # Op 0,01 g zoals de andere uitgangen (bewaard op 0,0001 g; de productowner 9 dec "1a").
            "batch_g": str(gram_tonen(recipe.batch_g)) if recipe.batch_g else None,
            "production_loss": (str(recipe.production_loss) if recipe.production_loss else None),
            "bake_loss": str(recipe.bake_loss) if recipe.bake_loss else None,
        },
        status=201,
    )

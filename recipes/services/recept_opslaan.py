"""Eén opslag voor structuur en productie samen, in één transactie (COMMIT_R12a, ADR-0028, P4).

``sla_recept_op`` haalt beide delen door ``pas_toe`` en ``schrijf_vorm`` (via de structuur- en de
productieopslag, die dat sinds R6e/R6f doen). Weigert een deel, dan blijft er niets van het andere
staan (K10). Het stuksgewicht is geen invoer (R16e): de productie neemt aantal, verlies en de
batch; een meegestuurd stuksgewicht wordt hier opnieuw geweigerd (fail-closed, naast de
serializer).

Verlies: een leeg meegestuurd veld = volgt de standaard van de bakkerij (``verlies_standaard``).
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.translation import gettext as _

from core.services.activity_log import log_activity

# Wat de productie neemt (``update_recipe_production``); geen stuksgewicht (R16e).
PRODUCTIEVELDEN = frozenset(
    {
        "default_quantity",
        "production_loss",
        "bake_loss",
        "houd_voorraad",
        "uitgang",
        "voorraad_eenheid",
        "batch_invoer",
        "batch_g",
    }
)

if TYPE_CHECKING:
    from core.models import Tenant
    from recipes.models import Recipe


class Verouderd(ValidationError):
    """Het recept is na het laden door een ander gewijzigd (stale-write, 409)."""


def sla_recept_op(
    recept: Recipe,
    tenant: Tenant,
    structuur: dict[str, Any] | None,
    productie: dict[str, Any] | None,
    *,
    loaded_updated_at: datetime | None,
    verlies_standaard: tuple[bool, bool] = (False, False),
    actor: Any = None,
    request: Any = None,
) -> Recipe:
    """Bewaar *structuur* (argumenten van ``update_recipe_structure``) en *productie* (die van
    ``update_recipe_production``) samen; geeft het verse recept.

    Raises:
        Verouderd: het recept is na *loaded_updated_at* gewijzigd.
        ValidationError: geen stale-write-guard, een ander bakkerij, of een regel weigert; niets
            is bewaard.
    """
    from recipes.services.recipe_structure_update import update_recipe_structure
    from recipes.services.recipe_update import update_recipe_production

    if loaded_updated_at is None:
        raise ValidationError("Stale-write-guard: loaded_updated_at ontbreekt (fail-closed)")
    if recept.tenant_id != tenant.pk:
        raise ValidationError("Recept hoort niet bij deze bakkerij.")
    if productie and not set(productie) <= PRODUCTIEVELDEN:
        onbekend = ", ".join(sorted(set(productie) - PRODUCTIEVELDEN))
        raise ValidationError(
            f"Onbekend productieveld: {onbekend}. "
            + _("Recept is intussen gewijzigd - herlaad de pagina")
        )
    if not structuur and not productie and not any(verlies_standaard):
        raise ValidationError(_("Minimaal 1 veld vereist (productie of voorraad)."))
    with transaction.atomic():
        recept = type(recept).objects.select_for_update().get(pk=recept.pk, tenant=tenant)
        if loaded_updated_at < recept.updated_at:
            raise Verouderd(_("Recept is intussen gewijzigd - herlaad de pagina"))
        if structuur:
            update_recipe_structure(
                recipe=recept,
                tenant=tenant,
                actor=actor,
                request=request,
                **{**structuur, "loaded_updated_at": loaded_updated_at},
            )
            recept.refresh_from_db()
        if productie or any(verlies_standaard):
            update_recipe_production(
                recipe=recept,
                actor=actor,
                request=request,
                verlies_standaard=verlies_standaard,
                **(productie or {}),
            )
            recept.refresh_from_db()
        log_activity(
            tenant=tenant,
            actor=actor,
            action="recipe_saved",
            target_type="recipe",
            target_id=recept.pk,
            target_label=recept.name,
            changes={"structuur": bool(structuur), "productie": bool(productie)},
            request=request,
        )
    return recept

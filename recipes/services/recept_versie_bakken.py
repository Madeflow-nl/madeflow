"""Hoe vaak is er met een receptversie gebakken (ADR-0023, PLAN_RECEPT_VERSIES COMMIT_B12).

Geen extra veld op bakrecords: elke versie heeft een venster (``in_gebruik_van`` tot
``in_gebruik_tot``), en een bak hoort bij de versie in wiens venster hij werd afgerond. De bakken
komen uit ``GemeldeBak`` (de ovenwekker), per product; een variant zonder eigen recept bakt met
het recept van zijn hoofdproduct. Een subrecept heeft geen eigen product en dus hier geen bakken.
"""

from __future__ import annotations

from typing import Any

from django.db.models import Q

from production.models import GemeldeBak
from recipes.models import Recipe
from recipes.models_versie import RecipeVersion


def gebakken_per_versie(recipe: Recipe) -> dict[int, dict[str, Any]]:
    """Per versie-id: ``{"dagen", "stuks", "laatste"}`` (laatste = ISO-datum of None).

    Alleen versies die ooit in gebruik waren staan erin. Twee queries, hoeveel versies er ook
    zijn: de vensters en de bakken van de producten van dit recept.
    """
    # audit: geen gebruikersactie - alleen lezen
    vensters = list(
        RecipeVersion.objects.filter(
            tenant_id=recipe.tenant_id, recipe=recipe, in_gebruik_van__isnull=False
        ).values_list("pk", "in_gebruik_van", "in_gebruik_tot")
    )
    if not vensters:
        return {}
    bakken = GemeldeBak.objects.filter(tenant_id=recipe.tenant_id).filter(
        Q(product__recipe=recipe) | Q(product__recipe__isnull=True, product__parent__recipe=recipe)
    )
    uitkomst: dict[int, dict[str, Any]] = {
        pk: {"dagen": set(), "stuks": 0, "laatste": None} for pk, _, _ in vensters
    }
    for afgerond, bakdatum, aantal in bakken.values_list("afgerond_op", "bakdatum", "aantal"):
        for pk, van, tot in vensters:
            if van <= afgerond and (tot is None or afgerond < tot):
                telling = uitkomst[pk]
                telling["dagen"].add(bakdatum)
                telling["stuks"] += aantal
                break
    for telling in uitkomst.values():
        dagen = telling["dagen"]
        telling["laatste"] = max(dagen).isoformat() if dagen else None
        telling["dagen"] = len(dagen)
    return uitkomst

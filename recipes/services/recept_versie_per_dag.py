"""Welke receptversie gold op welke dag: voor massabalans en trace (ADR-0023, R16i deel 4a).

Een dag rekent met de versie die die dag gold, niet met het live recept:

- **gepland**: een geplande versie met ingangsdatum op of vóór de dag (zoals het werkvel van die
  dag, ``geplande_versies_voor``; een versie die botst met live telt niet);
- **eerder**: een recept (of subrecept) dat sinds die dag een andere versie in gebruik nam, rekent
  die dag met de versie die toen in gebruik was. De ingang van een versie is zijn ingangsdatum,
  anders de dag van ``in_gebruik_van``. Ligt de dag vóór de eerste versie, dan is er niets
  vastgelegd en rekent hij op de tabellen (zoals vóór 4a).

De versies gaan als stand mee (``reken_met_versies``): er wordt niets geschreven. Alleen lezen.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from typing import Any

from django.utils import timezone

from recipes.models import RecipeComposition
from recipes.models_versie import RecipeVersion, RecipeVersionStatus
from recipes.services.recept_versie_dag import geplande_tot

Dagversies = tuple[RecipeVersion, ...]


def _diepten(tenant: Any, recipe_ids: Iterable[int]) -> dict[int, int]:
    """De recepten (diepte 0) plus hun geneste subrecepten met de diepte waarop ze voorkomen."""
    diepte = dict.fromkeys(recipe_ids, 0)
    rand, niveau = set(diepte), 0
    while rand:
        niveau += 1
        kinderen = set(
            RecipeComposition.objects.filter(
                parent_recipe__tenant=tenant, parent_recipe_id__in=rand
            ).values_list("child_recipe_id", flat=True)
        )
        rand = kinderen - diepte.keys()
        for pk in kinderen:
            diepte[pk] = max(diepte.get(pk, 0), niveau)
    return diepte


def _ingang(versie: RecipeVersion) -> date | None:
    if versie.ingangsdatum is not None:
        return versie.ingangsdatum
    if versie.in_gebruik_van is not None:
        return timezone.localtime(versie.in_gebruik_van).date()
    return None


def _eerder_op(vensters: list[tuple[date, RecipeVersion]], dag: date) -> RecipeVersion | None:
    """De versie die op *dag* gold, als dat een eerdere versie is (niet die in gebruik)."""
    geldig = None
    for ingang, versie in vensters:
        if ingang > dag:
            break
        geldig = versie
    return geldig if geldig is not None and geldig.status == RecipeVersionStatus.EERDER else None


def versies_per_dag(
    tenant: Any, recipe_ids: Iterable[int], dagen: Iterable[date]
) -> dict[date, Dagversies]:
    """Per dag de versies waarmee die dag rekent (leeg = de tabellen); voor ``reken_met_versies``.

    Een vaste volgorde (subrecepten vóór hun hoofdrecept, dan de geplande versies op ingang), zodat
    dagen met dezelfde versies samen gerekend kunnen worden. Queries: de subrecepten per niveau,
    de versies in gebruik en eerder, de geplande versies; niet per dag.
    """
    # audit: geen gebruikersactie - alleen lezen
    dagen = sorted(set(dagen))
    if not dagen or not getattr(tenant, "receptversies_aan", False):
        return {}
    diepte = _diepten(tenant, recipe_ids)
    vensters: dict[int, list[tuple[date, RecipeVersion]]] = {}
    for versie in (
        RecipeVersion.objects.for_tenant(tenant)
        .filter(
            recipe_id__in=diepte.keys(),
            status__in=(RecipeVersionStatus.IN_GEBRUIK, RecipeVersionStatus.EERDER),
        )
        .select_related("recipe")
        .order_by("in_gebruik_van", "nummer")
    ):
        ingang = _ingang(versie)
        if ingang is not None:
            vensters.setdefault(versie.recipe_id, []).append((ingang, versie))
    for lijst in vensters.values():
        lijst.sort(key=lambda iv: (iv[0], iv[1].in_gebruik_van or timezone.now(), iv[1].nummer))
    geplande = geplande_tot(tenant, diepte.keys(), dagen[-1])[0]

    uitkomst: dict[date, Dagversies] = {}
    for dag in dagen:
        gepland = [v for v in geplande if v.ingangsdatum is not None and v.ingangsdatum <= dag]
        bezet = {v.recipe_id for v in gepland}
        eerder = [
            v
            for pk, lijst in vensters.items()
            if pk not in bezet and (v := _eerder_op(lijst, dag)) is not None
        ]
        eerder.sort(key=lambda v: (-diepte.get(v.recipe_id, 0), v.recipe_id))
        if eerder or gepland:
            uitkomst[dag] = (*eerder, *gepland)
    return uitkomst

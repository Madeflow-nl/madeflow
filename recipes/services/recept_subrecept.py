"""Gedeelde subrecepten in proeven (ADR-0023 besluit 4, PLAN_RECEPT_VERSIES COMMIT_B7).

Wijzigt een proef ook een subrecept, dan wordt die wijziging een *kindproef*: een
``RecipeVersion`` van het subrecept met ``hoort_bij`` = de proef van het hoofdrecept. Gebruiken
meer recepten het subrecept, dan kiest de bakker elke keer:

- ``alle``: het subrecept zelf wijzigt; alle recepten die het gebruiken rekenen ermee.
- ``eigen``: bij in gebruik nemen komt er een kopie van het subrecept met de wijziging, en alleen
  dit hoofdrecept gaat die kopie gebruiken. De andere recepten merken niets.

Hoofdrecept en kindproeven gaan samen in gebruik (``herstel_met_kinderen``), in dezelfde
transactie; de bereiding voor een geplande dag rekent op dezelfde manier.
"""

from __future__ import annotations

import copy
from typing import Any

from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _

from core.services.activity_log import log_activity
from recipes.models import Recipe, RecipeComposition
from recipes.models_versie import RecipeVersion, RecipeVersionStatus
from recipes.services.recept_versie import herstel_snapshot

ALLE = "alle"
EIGEN = "eigen"


class SubreceptKeuzeNodig(ValidationError):
    """Een gewijzigd subrecept wordt door meer recepten gebruikt; de bakker moet kiezen.

    ``self.subrecepten``: ``[{"id", "naam", "gebruikers": [namen]}]`` voor het scherm.
    """

    def __init__(self, subrecepten: list[dict[str, Any]]) -> None:
        super().__init__(_("Kies per gedeeld subrecept: alleen dit recept of alle recepten."))
        self.subrecepten = subrecepten


def gebruikers_van(child: Recipe) -> list[Recipe]:
    """De actieve recepten van dezelfde bakkerij die *child* als subrecept gebruiken."""
    # audit: geen gebruikersactie - alleen lezen
    ids = RecipeComposition.objects.filter(
        child_recipe=child, parent_recipe__tenant=child.tenant, parent_recipe__is_active=True
    ).values_list("parent_recipe_id", flat=True)
    return list(Recipe.objects.filter(pk__in=ids, tenant_id=child.tenant_id).order_by("name"))


def alle_gebruikers_van(child: Recipe) -> list[Recipe]:
    """Alle actieve recepten die *child* gebruiken, ook via een tussenrecept (op naam).

    Amandelspijs zit in Speculaas, Speculaas in het Sinterklaaszakje: het zakje krijgt de
    allergenen van de spijs net zo goed (koude blik 9453906d4, middel 4). Eén query per niveau;
    een kring (die opslaan al weigert) loopt niet rond.
    """
    # audit: geen gebruikersactie - alleen lezen
    gezien: set[int] = {child.pk}
    rand: set[int] = {child.pk}
    while rand:
        ids = set(
            RecipeComposition.objects.filter(
                child_recipe_id__in=rand,
                parent_recipe__tenant_id=child.tenant_id,
                parent_recipe__is_active=True,
            ).values_list("parent_recipe_id", flat=True)
        )
        rand = ids - gezien
        gezien |= rand
    gezien.discard(child.pk)
    return list(Recipe.objects.filter(pk__in=gezien, tenant_id=child.tenant_id).order_by("name"))


def bepaal_keuzes(
    recipe: Recipe, gewijzigde_ids: list[int], keuzes: dict[int, str]
) -> dict[int, str]:
    """Keuze per gewijzigd subrecept; weigert (SubreceptKeuzeNodig) als er een ontbreekt.

    Een subrecept dat alleen dit recept gebruikt, heeft niets te kiezen: ``alle``.
    """
    # audit: geen gebruikersactie - alleen lezen
    uitkomst: dict[int, str] = {}
    open_: list[dict[str, Any]] = []
    for child in Recipe.objects.filter(tenant=recipe.tenant, pk__in=gewijzigde_ids):
        anderen = [r for r in gebruikers_van(child) if r.pk != recipe.pk]
        keuze = keuzes.get(child.pk, "")
        if not anderen:
            uitkomst[child.pk] = ALLE
        elif keuze in (ALLE, EIGEN):
            uitkomst[child.pk] = keuze
        else:
            open_.append(
                {"id": child.pk, "naam": child.name, "gebruikers": [r.name for r in anderen]}
            )
    if open_:
        raise SubreceptKeuzeNodig(open_)
    return uitkomst


def actieve_kindproeven(versie: RecipeVersion) -> list[RecipeVersion]:
    """De kindproeven die met *versie* meegaan (niet weggegooid)."""
    return list(
        versie.kindproeven.exclude(status=RecipeVersionStatus.WEGGEGOOID)
        .select_related("recipe")
        .order_by("pk")
    )


def kopienaam_basis(child: Recipe, hoofd: Recipe) -> str:
    """De naam van de kopie bij "eigen", vóór de volgnummers tegen een bezette naam."""
    return f"{child.name} ({hoofd.name})"[:190]


def _kopienaam(child: Recipe, hoofd: Recipe) -> str:
    basis = kopienaam_basis(child, hoofd)
    naam, n = basis, 2
    while Recipe.objects.filter(tenant=child.tenant, name=naam).exists():
        naam, n = f"{basis} {n}", n + 1
    return naam


def herstel_met_kinderen(
    versie: RecipeVersion, *, actor: Any = None, request: Any = None
) -> dict[int, Recipe]:
    """Zet *versie* en zijn kindproeven in de live tabellen (aanroeper geeft de transactie).

    ``alle``: het subrecept krijgt de snapshot van de kindproef. ``eigen``: er komt een kopie
    van het subrecept met die snapshot, en de koppeling van het hoofdrecept wijst ernaar.

    Returns: per kindproef-id de kopie die voor ``eigen`` is gemaakt.
    """
    snapshot = copy.deepcopy(versie.snapshot)
    kopieen: dict[int, Recipe] = {}
    gekoppeld = {k["child_recipe_id"] for k in snapshot.get("koppelingen", [])}
    for kind in actieve_kindproeven(versie):
        if kind.recipe_id not in gekoppeld:
            continue  # vangnet: een subrecept dat niet meer in het hoofdrecept zit, wijzigt niet
        if kind.subrecept_keuze == EIGEN:
            kopie = Recipe.objects.create(
                tenant=versie.tenant, name=_kopienaam(kind.recipe, versie.recipe)
            )
            kind_snapshot = copy.deepcopy(kind.snapshot)
            kind_snapshot["recept"]["name"] = kopie.name
            herstel_snapshot(kopie, kind_snapshot, actor=actor, request=request)
            for koppeling in snapshot["koppelingen"]:
                if koppeling["child_recipe_id"] == kind.recipe_id:
                    koppeling["child_recipe_id"] = kopie.pk
                    koppeling["naam"] = kopie.name
            kopieen[kind.pk] = kopie
            log_activity(
                tenant=versie.tenant,
                actor=actor,
                action="recipe_subrecipe_copied",
                target_type="recipe",
                target_id=kopie.pk,
                target_label=f"{kind.recipe.name} -> {kopie.name}"[:200],
                request=request,
            )
        else:
            herstel_snapshot(kind.recipe, kind.snapshot, actor=actor, request=request)
    herstel_snapshot(versie.recipe, snapshot, actor=actor, request=request)
    return kopieen


def bouwt_op_live(versie: RecipeVersion) -> bool:
    """Bouwt *versie* (en elke kindproef) nog op wat er nu live staat?

    Onwaar als sinds het maken een andere versie in gebruik is genomen of het recept buiten het
    scherm om is gewijzigd; dan zou in gebruik nemen die stand stil terugdraaien. Het scherm meldt
    dat vooraf (``gevolgen_van``: ``basis_is_huidig``).
    """
    # audit: geen gebruikersactie - alleen lezen
    from recipes.services.recept_versie import bouw_snapshot, huidige_versie, zelfde_stand

    huidig = huidige_versie(versie.recipe)
    if huidig is None or versie.basis_id != huidig.pk:
        return False
    if not zelfde_stand(huidig.snapshot, bouw_snapshot(versie.recipe)):
        return False
    return all(bouwt_op_live(kind) for kind in actieve_kindproeven(versie))


def andere_planning(versie: RecipeVersion) -> RecipeVersion | None:
    """Een geplande versie die botst met het plannen van *versie* (of None).

    Per recept hooguit één geplande versie, ook voor subrecepten: een kindproef mag niet naast
    een eigen planning van dat subrecept staan (of naast een kindproef van een ander hoofdrecept),
    anders rekenen bereiding en nacht met verschillende standen.
    """
    # audit: geen gebruikersactie - alleen lezen
    eigen_ids = {versie.pk} | {k.pk for k in actieve_kindproeven(versie)}
    kind_recepten = [k.recipe_id for k in actieve_kindproeven(versie)]
    botsend = (
        RecipeVersion.objects.filter(
            tenant=versie.tenant,
            status=RecipeVersionStatus.GEPLAND,
            recipe_id__in=kind_recepten,
        )
        .exclude(pk__in=eigen_ids)
        .first()
    )
    if botsend is None:
        # Het hoofdrecept zelf als subrecept in de planning van een ander hoofdrecept.
        botsend = (
            RecipeVersion.objects.filter(
                tenant=versie.tenant,
                status=RecipeVersionStatus.GEPLAND,
                recipe_id=versie.recipe_id,
                hoort_bij__isnull=False,
            )
            .exclude(pk__in=eigen_ids)
            .first()
        )
    return botsend

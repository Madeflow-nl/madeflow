"""Omzetting per vorm voor een hele bakkerij (COMMIT_R7c): het commando ``recept_rekenweg omzetten``.

Zet elk recept om met de regel van zijn vorm (``omzetting_per_vorm``) en meet het scherm van elk
recept van de bakkerij voor en na. Een droogloop draait alles terug; schrijven weigert als een
eigen regel of een tak verder schuift dan 0,01 g. Binnen een geneste tak mag het (gemeld).
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.db import transaction

from recipes.models import Recipe, RecipeComposition
from recipes.services.omzetting_per_vorm import (
    BUITEN,
    GRENS,
    Omzetting,
    Plan,
    pas_toe_op,
    plan_voor,
    scherm_per_regel,
)

if TYPE_CHECKING:
    from core.models import Tenant


class SchermVerschuift(Exception):
    """Het scherm van een recept zou meer dan 0,01 g per regel of tak verschuiven."""

    def __init__(self, uitkomsten: list[Omzetting]) -> None:
        self.uitkomsten = uitkomsten
        namen = ", ".join(
            f"{u.recept_id} ({'niet te meten' if u.niet_te_meten else f'{u.max_verschil_g} g'})"
            for u in uitkomsten
            if u.verschuift
        )
        super().__init__(f"Het scherm verschuift meer dan {GRENS} g bij: {namen}")


def _diepte(recept_id: int, kinderen: dict[int, list[int]], bezig: frozenset[int]) -> int:
    if recept_id in bezig:
        return 0
    return 1 + max(
        (_diepte(k, kinderen, bezig | {recept_id}) for k in kinderen.get(recept_id, [])),
        default=0,
    )


def _scherm_of_fout(recept: Recipe) -> dict[str, Decimal] | None:
    try:
        return scherm_per_regel(recept)
    except (ValueError, ArithmeticError):
        return None


def zet_recepten_om(recepten: list[Recipe], *, actor: Any = None) -> list[Omzetting]:
    """Zet elk recept van *recepten* om volgens zijn vorm; de rest blijft, met de reden.

    Vorm en scherm liggen vast vóór de eerste wijziging (een omgezet voordeeg verandert niet
    welke regel zijn brood krijgt); daarna kinderen eerst. Gemeten wordt elk recept van dezelfde
    bakkerij(en), ook een brood dat alleen een omgezet voordeeg gebruikt. Schrijft; de aanroeper
    regelt de transactie.
    """
    alle = list(
        Recipe.objects.filter(tenant__pk__in={r.tenant_id for r in recepten})
        .select_related("tenant")
        .order_by("pk")
    )
    kinderen: dict[int, list[int]] = {}
    for ouder, kind in RecipeComposition.objects.filter(parent_recipe__in=alle).values_list(
        "parent_recipe_id", "child_recipe_id"
    ):
        kinderen.setdefault(ouder, []).append(kind)
    gevraagd = {r.pk for r in recepten}
    alle_tenant = {r.pk: r.tenant_id for r in alle}
    volgorde = sorted(alle, key=lambda r: (_diepte(r.pk, kinderen, frozenset()), r.pk))
    voor = {r.pk: _scherm_of_fout(r) for r in volgorde}
    plannen: dict[int, Plan] = {}
    for recept in volgorde:
        try:
            plannen[recept.pk] = plan_voor(recept) if recept.pk in gevraagd else Plan("", BUITEN)
        except (ValueError, ArithmeticError) as exc:
            plannen[recept.pk] = Plan("", f"niet door te rekenen: {exc}")
    uit = [pas_toe_op(r, plannen[r.pk], actor) for r in volgorde]
    for rij in uit:
        oud, na = voor[rij.recept_id], _scherm_of_fout(
            Recipe.objects.get(pk=rij.recept_id, tenant__pk=alle_tenant[rij.recept_id])
        )
        if oud is not None and na is not None:
            rij.meet(oud, na)
        elif oud is not None:
            rij.niet_te_meten = True
    return [rij for rij in uit if rij.recept_id in gevraagd or rij.verschuift]


class _Terug(Exception):
    pass


def zet_bakkerij_om(tenant: Tenant, *, schrijf: bool = False, actor: Any = None) -> list[Omzetting]:
    """Zet elk recept van *tenant* om, in één transactie.

    Zonder *schrijf* wordt alles teruggedraaid (droogloop). Met *schrijf* wordt geweigerd
    (``SchermVerschuift``, niets geschreven) als een eigen regel of een tak verder schuift dan
    0,01 g, of als een scherm dat vooraf te rekenen was het daarna niet meer is; schuiven binnen
    een geneste tak mag (wordt gemeld). *actor* staat in de audit trail bij elk omgezet recept.
    """
    recepten = list(Recipe.objects.for_tenant(tenant).select_related("tenant").order_by("pk"))
    uitkomsten: list[Omzetting] = []
    try:
        with transaction.atomic():
            uitkomsten = zet_recepten_om(recepten, actor=actor)
            if schrijf and any(u.verschuift for u in uitkomsten):
                raise SchermVerschuift(uitkomsten)
            if not schrijf:
                raise _Terug
    except _Terug:
        pass
    return uitkomsten

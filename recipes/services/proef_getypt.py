"""Een open proef met de getypte wijzigingen van het scherm (COMMIT_R9c, ADR-0023, ADR-0027).

De lijst ``{veld, sleutel, waarde, eenheid}`` van ``recept_getypt`` geldt sinds R9c ook in een
proef: de kindproeven en de proef terug in de tabellen (zoals ``proefstand``), dan de lijst erop
met ``sla_getypt_op``, in een transactie die de aanroeper terugdraait.

Een regel die alleen in de proef bestaat, toont het detail van de proef met een negatieve sleutel
(``stand._snapshot_regels``); na het herstel heeft hij een echte rij. ``getypte_proefstand``
vertaalt die sleutel met dezelfde toewijzing; een sleutel die niet te vertalen is, weigert
(``recept_getypt._regel``, fail-closed).

Hetzelfde voor een regel die alleen in een kindproef bestaat (``kind`` erbij) en voor een koppel
dat alleen in de proef bestaat: het detail toont dat met ``koppel_id`` = min het subrecept-id
(``versie_lezen._componenten``); na het herstel is het de echte koppeling naar dat subrecept
(koude blik 7f7b4953d, M2: zulke getallen vielen stil weg).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

from django.db import transaction

from core.services.activity_log import geen_audit
from recipes.models import Recipe

if TYPE_CHECKING:
    from recipes.models_versie import RecipeVersion

# Velden waarvan de sleutel een regel van het recept zelf is.
_REGELVELDEN = frozenset({"regel", "verwijder_regel", "weekwater", "volgorde", "wissel"})
# Met ``kind``: een regel van dat subrecept.
_KINDVELDEN = frozenset({"kindregel", "verwijder_kindregel", "weekwater", "volgorde", "wissel"})
_KOPPELVELDEN = frozenset({"koppel", "verwijder_koppel"})


def _proefsleutels(proef: RecipeVersion, recipe: Recipe, voor: list[Any]) -> dict[str, str]:
    """Negatieve sleutel van het detail -> het rij-id na het herstel (zelfde snapshotvolgorde)."""
    from recipes.services.calc.stand import _live_regels, _snapshot_regels

    na = _snapshot_regels(proef.snapshot, _live_regels(recipe))
    return {
        str(v.regel_id): str(n.regel_id)
        for v, n in zip(voor, na, strict=True)
        if v.regel_id < 0 and n.regel_id > 0
    }


def _koppelsleutels(recipe: Recipe) -> dict[str, str]:
    """``-<subrecept-id>`` van het detail -> de koppeling na het herstel."""
    from recipes.models import RecipeComposition

    return {
        str(-kind): str(pk)
        for kind, pk in RecipeComposition.objects.filter(parent_recipe_id=recipe.pk).values_list(
            "child_recipe_id", "pk"
        )
    }


def _vertaal(
    g: dict[str, Any],
    sleutels: dict[str, str],
    kindsleutels: dict[int, dict[str, str]],
    koppels: dict[str, str],
) -> dict[str, Any]:
    """Een getypte wijziging met de sleutel van na het herstel (onbekend blijft onbekend)."""
    veld, sleutel, kind = g["veld"], str(g["sleutel"]), g.get("kind")
    if kind and veld in _KINDVELDEN:
        tabel = kindsleutels.get(int(kind), {})
    elif not kind and veld in _REGELVELDEN:
        tabel = sleutels
    elif veld in _KOPPELVELDEN:
        tabel = koppels
    else:
        return g
    return {**g, "sleutel": tabel.get(sleutel, sleutel)}


@contextmanager
def getypte_proefstand(
    proef: RecipeVersion,
    getypt: list[dict[str, Any]],
    producten: list[dict[str, Any]] | None = None,
    kop: dict[str, Any] | None = None,
) -> Iterator[Recipe]:
    """Zet de proef met de getypte wijzigingen in de tabellen, binnen een transactie.

    De aanroeper leest binnen het ``with``-blok en draait de transactie terug door een
    uitzondering te gooien (zoals ``recept_proef.proefstand``).

    Raises:
        ValidationError: zoals ``recept_getypt.vorm_na_getypt`` (ook een sleutel die niet bij
            de proef hoort).
    """
    from recipes.services.calc.stand import _live_regels, _snapshot_regels
    from recipes.services.productgewicht import zet_producten_in_proef
    from recipes.services.recept_getypt import sla_getypt_op
    from recipes.services.recept_subrecept import actieve_kindproeven
    from recipes.services.recept_versie import herstel_snapshot

    recipe = proef.recipe
    with geen_audit(), transaction.atomic():
        voor = _snapshot_regels(proef.snapshot, _live_regels(recipe))
        kinderen = actieve_kindproeven(proef)
        kind_voor = {k.pk: _snapshot_regels(k.snapshot, _live_regels(k.recipe)) for k in kinderen}
        for kind in kinderen:
            herstel_snapshot(kind.recipe, kind.snapshot)
        herstel_snapshot(recipe, proef.snapshot)
        recipe.refresh_from_db()
        sleutels = _proefsleutels(proef, recipe, voor)
        kindsleutels = {k.recipe_id: _proefsleutels(k, k.recipe, kind_voor[k.pk]) for k in kinderen}
        koppels = _koppelsleutels(recipe)
        vertaald = [_vertaal(g, sleutels, kindsleutels, koppels) for g in getypt]
        sla_getypt_op(
            recipe,
            recipe.tenant,
            vertaald,
            loaded_updated_at=recipe.updated_at,
            kop=kop,
            in_proef=True,
        )
        recipe.refresh_from_db()
        if producten:
            zet_producten_in_proef(recipe, producten)
        yield recipe


def voorbeeld_proef_getypt(
    proef: RecipeVersion,
    getypt: list[dict[str, Any]],
    producten: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Het rekenblad van de proef zoals het na "proef opslaan" met *getypt* zou zijn; schrijft
    niets (de transactie gaat terug).

    Raises:
        ValidationError: zoals ``getypte_proefstand``.
    """
    from recipes.services.rekenblad import rekenblad
    from recipes.services.rekenblad_voorbeeld import _Terugdraaien, met_in_gebruik

    try:
        with getypte_proefstand(proef, getypt, producten) as recipe:
            vers = Recipe.objects.select_related("tenant").get(
                pk=recipe.pk, tenant_id=recipe.tenant_id
            )
            raise _Terugdraaien(rekenblad(vers))
    except _Terugdraaien as klaar:
        return met_in_gebruik(klaar.uitkomst, proef)

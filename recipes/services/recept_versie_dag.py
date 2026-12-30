"""De receptversie die op een bakdag geldt (ADR-0023 besluit 3, PLAN_RECEPT_VERSIES COMMIT_B6).

Een geplande versie staat nog niet in de live tabellen. Voor een bereiding van een dag op of na
de ingangsdatum moet toch met die versie gerekend worden. Sinds COMMIT_R14c gebeurt dat zonder te
schrijven: de snapshots worden standen in het geheugen (``calc/stand.py``) en de berekening krijgt
ze mee (``Versiestand``). Alleen een deeg dat ook op de snapshot niet eenduidig is (eigenaar R7c)
rekent nog op de oude weg: herstellen in een transactie die daarna wordt teruggedraaid.

Zonder geplande versies (schakelaar uit, of niets gepland) is er geen enkel verschil met
vroeger: ``reken_met_versies`` roept dan direct de berekening aan.
"""

from __future__ import annotations

import copy
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from django.db import transaction
from django.db.models import Q

from products.models import Product
from recipes.models import RecipeComposition
from recipes.models_versie import RecipeVersion, RecipeVersionStatus
from recipes.services.calc.bereken import recept_van
from recipes.services.calc.stand import NietEenduidig, Stand, stand_uit_snapshot
from recipes.services.recept_versie import gepland_botst_met_live

_MET_KINDPROEVEN = (RecipeVersionStatus.PROEF, RecipeVersionStatus.GEPLAND)


class _Terug(Exception):
    pass


class OudeWeg(Exception):
    """Deze versies zijn niet als standen in het geheugen te zetten; reken op de oude weg."""


@dataclass(frozen=True)
class Versiestand:
    """Geplande versies als stand in het geheugen, voor één berekening (COMMIT_R14c).

    ``standen``: per recept-id de stand (``bereken(..., standen=)``); een subrecept met bereik
    "eigen" geldt alleen direct onder zijn hoofdrecept (``Stand.alleen_onder``).
    ``producten``: per recept-id de productregels van zijn snapshot (``product_id`` ->
    stuks per batch, gewicht per stuk, hele batches), zoals herstel ze op de gekoppelde
    producten zou zetten. ``eigen``: per hoofdrecept de subrecepten met bereik "eigen" en de naam
    van de kopie die in gebruik nemen zou maken; de bereiding houdt ze apart van hetzelfde
    subrecept onder andere recepten. ``teruggedraaid``: de oude weg; de versies staan dan zelf in
    de tabellen (binnen een teruggedraaide transactie) en de berekening leest die vers.
    """

    standen: dict[int, Stand] = field(default_factory=dict)
    producten: dict[int, dict[int, dict[str, Any]]] = field(default_factory=dict)
    eigen: dict[int, dict[int, str]] = field(default_factory=dict)
    teruggedraaid: bool = False


def _zet(standen: dict[int, Stand], pk: int, stand: Stand | None, bezet: set[int]) -> None:
    """Zet *stand* onder *pk*; een tweede stand van hetzelfde recept met een ander bereik past
    niet in één berekening (herstel zou een kopie maken): dan de oude weg."""
    if pk in bezet:
        raise OudeWeg("twee standen voor hetzelfde recept")
    bezet.add(pk)
    if stand is not None:
        standen[pk] = stand


def versiestand_van(versies: Iterable[RecipeVersion]) -> Versiestand:
    """De standen van *versies* zoals ``herstel_met_kinderen`` ze na elkaar zou wegzetten.

    Kindproef "alle": het subrecept zelf. "eigen": alleen onder het hoofdrecept (herstel maakt
    daar een kopie). Een kindproef van een subrecept dat niet meer gekoppeld is, telt niet (zoals
    herstel). Alleen lezen.

    Raises:
        NietEenduidig: een deeg dat ook op de snapshot niet eenduidig is (tot R7c).
        OudeWeg: twee standen voor hetzelfde recept (bijvoorbeeld "eigen" en "alle").
        ValueError, ValidationError: zoals ``stand_uit_snapshot``.
    """
    # audit: geen gebruikersactie - alleen lezen
    from recipes.services.recept_subrecept import EIGEN, actieve_kindproeven, kopienaam_basis

    standen: dict[int, Stand] = {}
    producten: dict[int, dict[int, dict[str, Any]]] = {}
    eigen: dict[int, dict[int, str]] = {}
    bezet: set[int] = set()
    for versie in versies:
        gekoppeld = {k["child_recipe_id"] for k in versie.snapshot.get("koppelingen", [])}
        # Een versie die in gebruik is (geweest) heeft geen kindproeven meer: die werden bij in
        # gebruik nemen versies van hun eigen (kopie van het) subrecept (R16i deel 4a).
        kinderen = actieve_kindproeven(versie) if versie.status in _MET_KINDPROEVEN else []
        for kind in kinderen:
            if kind.recipe_id not in gekoppeld:
                continue
            if kind.subrecept_keuze == EIGEN:
                onder = versie.recipe_id
                eigen.setdefault(onder, {})[kind.recipe_id] = kopienaam_basis(
                    kind.recipe, versie.recipe
                )
            else:
                onder = None
                producten[kind.recipe_id] = _producten(kind.snapshot)
            stand = stand_uit_snapshot(
                kind.recipe, kind.snapshot, alleen_onder=onder, standen=standen
            )
            _zet(standen, kind.recipe_id, stand, bezet)
        stand = stand_uit_snapshot(versie.recipe, versie.snapshot, standen=standen)
        _zet(standen, versie.recipe_id, stand, bezet)
        producten[versie.recipe_id] = _producten(versie.snapshot)
    return Versiestand(standen, {k: v for k, v in producten.items() if v}, eigen)


def met_versiegetallen(product: Product, stand: Versiestand) -> Product:
    """*product* met stuks per batch, gewicht en hele batches uit de versie van zijn recept,
    zoals herstel ze zou zetten (een kopie in het geheugen, nooit opgeslagen). ``hele_batches``
    alleen als de snapshot het kent (van vóór R14a niet). Werkvel, massabalans en trace."""
    recept = recept_van(product)
    rij = stand.producten.get(recept.pk, {}).get(product.pk) if recept is not None else None
    if rij is None:
        return product
    kopie: Product = copy.copy(product)
    for veld in ("stuks_per_batch", "weight_grams", "hele_batches"):
        if veld in rij:
            setattr(kopie, veld, rij[veld])
    return kopie


def _producten(snapshot: Mapping[str, Any]) -> dict[int, dict[str, Any]]:
    return {p["product_id"]: dict(p) for p in snapshot.get("producten", [])}


def bekijk_standen(versie: RecipeVersion, *, regel_ids: bool = False) -> dict[int, Stand]:
    """De standen van *versie* zoals het scherm hem opent, zonder schrijven.

    Proef en gepland: met de kindproeven op hun eigen subrecept, ook bij "eigen". Eerder: alleen
    de eigen snapshot. In gebruik: geen (de tabellen). ``regel_ids``: zoals bij
    ``stand_uit_snapshot`` (het rekenblad van de versie, R14d).

    Raises:
        NietEenduidig: zoals ``stand_uit_snapshot``.
    """
    # audit: geen gebruikersactie - alleen lezen
    from recipes.services.recept_subrecept import actieve_kindproeven

    if versie.status == RecipeVersionStatus.IN_GEBRUIK:
        return {}
    standen: dict[int, Stand] = {}
    if versie.status in (RecipeVersionStatus.PROEF, RecipeVersionStatus.GEPLAND):
        for kind in actieve_kindproeven(versie):
            stand = stand_uit_snapshot(
                kind.recipe, kind.snapshot, standen=standen, regel_ids=regel_ids
            )
            if stand is not None:
                standen[kind.recipe_id] = stand
    stand = stand_uit_snapshot(versie.recipe, versie.snapshot, standen=standen, regel_ids=regel_ids)
    if stand is not None:
        standen[versie.recipe_id] = stand
    return standen


def op_de_oude_weg[T](herstel: Callable[[], Any], berekening: Callable[[], T]) -> T:
    """Herstel en reken in een transactie die daarna wordt teruggedraaid (vóór R14c de enige weg;
    nu alleen nog voor een deeg dat niet eenduidig is, eigenaar R7c)."""
    uitkomst: list[T] = []
    try:
        with transaction.atomic():
            herstel()
            uitkomst.append(berekening())
            raise _Terug
    except _Terug:
        pass
    return uitkomst[0]


def _met_subrecepten(tenant: Any, recipe_ids: Iterable[int]) -> set[int]:
    """De recepten plus al hun (geneste) subrecepten."""
    alle = set(recipe_ids)
    rand = set(alle)
    while rand:
        kinderen = set(
            RecipeComposition.objects.filter(
                parent_recipe__tenant=tenant, parent_recipe_id__in=rand
            ).values_list("child_recipe_id", flat=True)
        )
        rand = kinderen - alle
        alle |= kinderen
    return alle


def geplande_versies_voor(
    tenant: Any, recipe_ids: Iterable[int], dagen: Iterable[date]
) -> tuple[list[RecipeVersion], list[RecipeVersion]]:
    """Welke geplande versies gelden voor een bereiding over *dagen*.

    Returns: (toepassen, niet_toegepast). ``toepassen``: ingangsdatum op of vóór de eerste dag,
    dus voor alle dagen geldig. ``niet_toegepast``: de ingangsdatum valt binnen de dagen, of het
    recept is na het plannen gewijzigd (de nacht zet hem dan ook niet live); de bereiding rekent
    met de huidige versie en de aanroeper meldt dat.
    """
    # audit: geen gebruikersactie - alleen lezen
    dagen = sorted(dagen)
    if not dagen or not getattr(tenant, "receptversies_aan", False):
        return [], []
    geplande, botsend = geplande_tot(tenant, _met_subrecepten(tenant, recipe_ids), dagen[-1])
    toepassen = [v for v in geplande if v.ingangsdatum and v.ingangsdatum <= dagen[0]]
    gemengd = [v for v in [*geplande, *botsend] if v not in toepassen]
    gemengd.sort(key=lambda v: (v.ingangsdatum, v.pk))
    return toepassen, gemengd


def geplande_tot(
    tenant: Any, ids: Iterable[int], laatste: date
) -> tuple[list[RecipeVersion], list[RecipeVersion]]:
    """De geplande versies die uiterlijk op *laatste* ingaan voor recepten *ids* (met hun
    subrecepten al erbij), op ingang: (geldig, botsend met live)."""
    ids = set(ids)
    geplande = list(
        RecipeVersion.objects.for_tenant(tenant)
        .filter(
            status=RecipeVersionStatus.GEPLAND,
            ingangsdatum__isnull=False,
            ingangsdatum__lte=laatste,
            hoort_bij__isnull=True,
        )
        # Een hoofdrecept in de bereiding, of een subrecept daarvan dat via een kindproef
        # "alle" wijzigt (dat raakt ook recepten van een ander hoofdrecept).
        .filter(
            Q(recipe_id__in=ids)
            | Q(kindproeven__recipe_id__in=ids, kindproeven__subrecept_keuze="alle")
        )
        .distinct()
        .select_related("recipe")
        .order_by("ingangsdatum", "pk")
    )
    botsend = [v for v in geplande if gepland_botst_met_live(v)]
    return [v for v in geplande if v not in botsend], botsend


def reken_met_versies[
    T
](
    versies: list[RecipeVersion],
    berekening: Callable[[Versiestand | None], T],
    bij_fout: Callable[[list[RecipeVersion]], None] | None = None,
) -> T:
    """Draai *berekening* alsof *versies* al in gebruik zijn; de database blijft onaangeroerd.

    *berekening* krijgt de ``Versiestand`` van de versies, of ``None``: reken met de huidige
    versies (geen versies, of de terugval). Lukt het niet om een versie als stand te zetten, dan
    rekent hij met de huidige versies (zoals de nacht die versie ook gepland laat) en krijgt
    ``bij_fout`` de versies voor een melding; een kapotte planning legt zo nooit de hele
    bereiding plat. Een deeg dat niet eenduidig is, rekent op de oude weg (``op_de_oude_weg``).
    """
    import logging

    if not versies:
        return berekening(None)
    try:
        try:
            stand = versiestand_van(versies)
        except (NietEenduidig, OudeWeg):
            from recipes.services.recept_subrecept import herstel_met_kinderen
            from recipes.services.recept_versie import herstel_snapshot

            def herstel() -> None:
                for versie in versies:
                    if versie.status in _MET_KINDPROEVEN:
                        herstel_met_kinderen(versie)
                    else:
                        herstel_snapshot(versie.recipe, versie.snapshot)

            return op_de_oude_weg(herstel, lambda: berekening(Versiestand(teruggedraaid=True)))
        return berekening(stand)
    except Exception:
        logging.getLogger(__name__).exception("geplande receptversie niet door te rekenen")
        if bij_fout is not None:
            bij_fout(versies)
    return berekening(None)


def versie_op_de_oude_weg[T](versie: RecipeVersion, berekening: Callable[[], T]) -> T:
    """Draai *berekening* alsof *versie* live staat, door te herstellen en terug te draaien.

    Alleen nog de terugval voor een deeg dat ook op de snapshot niet eenduidig is (eigenaar R7c):
    het detail (``versie_lezen``), het rekenblad en de grammen van een versie rekenen anders op
    ``bekijk_standen``. Proef en gepland: met de kindproeven op hun eigen subrecept, ook bij
    "eigen". In gebruik: de live stand zelf. De database blijft onaangeroerd.
    """
    from recipes.services.recept_subrecept import actieve_kindproeven
    from recipes.services.recept_versie import herstel_snapshot

    if versie.status == RecipeVersionStatus.IN_GEBRUIK:
        return berekening()

    def herstel() -> None:
        if versie.status in (RecipeVersionStatus.PROEF, RecipeVersionStatus.GEPLAND):
            for kind in actieve_kindproeven(versie):
                herstel_snapshot(kind.recipe, kind.snapshot)
        herstel_snapshot(versie.recipe, versie.snapshot)

    return op_de_oude_weg(herstel, berekening)

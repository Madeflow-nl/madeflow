"""De opslag van het receptscherm in het geheugen, voor het voorbeeld (COMMIT_R14d, ADR-0028).

``structuur_droog`` en ``productie_droog`` doen wat ``update_recipe_structure`` en
``update_recipe_production`` doen, met dezelfde controles en dezelfde vertaling naar ``pas_toe``
(``structuur_vorm``, ``productie_vorm``, ``productievelden``), maar schrijven niets: de uitkomst
is de vorm die opslaan zou wegzetten (als ``Stand``) en de producten zoals de opslag ze daarna
zou zetten (kopieën in het geheugen). Zo is "voorbeeld = opgeslagen" dezelfde code, geen tweede
vertaling.

Wat niet in het geheugen kan, is ``NietDroog``; het voorbeeld neemt dan de oude weg (de echte
opslag, teruggedraaid).

# audit: geen gebruikersactie - alleen lezen
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from recipes.services.calc.pas_toe.opslag import NietDroog, NietEenduidig
from recipes.services.calc.stand import Stand, recept_in_stand

if TYPE_CHECKING:
    from core.models import Tenant
    from recipes.models import Recipe
    from recipes.services.calc.pas_toe.vorm import Vorm


@dataclass(frozen=True)
class Basis:
    """Een open proef als begin van het voorbeeld (R14e): wat ``proefstand`` na herstel in de
    tabellen zou zetten, in het geheugen. ``recept``: kopie met de velden van de proef;
    ``regels``/``koppels``: de rijen zoals herstel ze schrijft; ``getallen``: de productgetallen
    van de snapshot."""

    stand: Stand
    recept: Recipe
    regels: list[Any]
    koppels: list[Any]
    getallen: dict[int, dict[str, Any]]


def basis_van_proef(proef: Any) -> Basis | None:
    """De stand van *proef* als ``Basis``; None als de proef de live stand is (de tabellen).

    Raises:
        NietDroog: een kindproef die van live afwijkt (zijn rijen lezen de opslagcontroles nog uit
            de tabellen) of een deeg dat niet eenduidig is (R7c).
    """
    from types import SimpleNamespace

    from recipes.models import Recipe as RecipeModel
    from recipes.services.calc.stand import NietEenduidig as GeenStand
    from recipes.services.recept_versie_dag import bekijk_standen
    from recipes.services.versie_lezen import Lezer

    try:
        standen = bekijk_standen(proef, regel_ids=True)
    except GeenStand as fout:
        raise NietDroog("niet eenduidig") from fout
    if set(standen) - {proef.recipe_id}:
        raise NietDroog("kindproef")
    stand = standen.get(proef.recipe_id)
    if stand is None:
        return None
    lezer = Lezer(proef.tenant_id, standen, {proef.recipe_id: proef.snapshot})
    recept = lezer.recept(RecipeModel.objects.select_related("tenant").get(pk=proef.recipe_id))
    koppels = [
        SimpleNamespace(**_koppel(k, i)) for i, (k, _kind) in enumerate(lezer.koppels(recept))
    ]
    return Basis(
        stand,
        recept,
        lezer.regels(recept),
        koppels,
        {p["product_id"]: p for p in proef.snapshot.get("producten", [])},
    )


def _koppel(k: Any, i: int) -> dict[str, Any]:
    velden = ("child_recipe_id", "role", "percentage", "amount_grams", "display_order")
    return {
        **{v: getattr(k, v) for v in velden},
        "is_main_dough_ingredient": k.is_main_dough_ingredient,
        "pk": i,
    }


def _producten(werk: Recipe, basis: Basis | None = None) -> list[Any]:
    from recipes.services.rekenblad_producten import gekoppelde_producten, met_getallen

    getallen = basis.getallen if basis is not None else {}
    return [copy.copy(met_getallen(p, getallen.get(p.pk))) for p in gekoppelde_producten(werk)]


def getallen_van(producten: list[Any]) -> dict[int, dict[str, Any]]:
    """Per product de getallen die ``rekenblad(productgetallen=)`` leest."""
    return {
        p.pk: {
            "stuks_per_batch": p.stuks_per_batch,
            "weight_grams": p.weight_grams,
            "hele_batches": p.hele_batches,
        }
        for p in producten
    }


def _volg(na: Recipe, producten: list[Any], vorig: Any) -> None:
    """``zet_productgewichten`` op de kopieën."""
    from recipes.services.productgewicht import gevolgde_gewichten

    for product, gram in gevolgde_gewichten(na, producten, vorig=vorig):
        product.weight_grams = gram


def hele_batches_droog(na: Recipe, producten: list[Any]) -> None:
    """``kies_bij_per_batch`` op de kopieën: per batch geworden, elk product zijn regel (R14a)."""
    from recipes.services.batch_yield import regel_hele_batches

    for product in producten:
        product.hele_batches = regel_hele_batches(na, product, andere=len(producten) - 1)


def _tabellen_zijn_de_vorm(werk: Recipe, vorm: Vorm) -> bool:
    """Staan de rijen van *werk* precies zoals *vorm* ze zou schrijven? Niet bij een oude gram
    naast een percentage (G8 laat die staan): de motor rekent daar per batch anders mee dan de
    vorm, dus dan kan een productiewijziging niet als stand."""
    from recipes.models import RecipeComposition, RecipeIngredient
    from recipes.services.calc.schrijf import _zoals_opgeslagen, gewenst_uit_vorm

    regels, koppels = gewenst_uit_vorm(vorm)

    def getal(model: Any, veld: str, waarde: Decimal | None) -> str:
        return str(_zoals_opgeslagen(model, veld, waarde))

    gewenst = sorted(
        (
            g.ingredient_id,
            getal(RecipeIngredient, "percentage", g.percentage),
            getal(RecipeIngredient, "amount_grams", g.amount_grams),
        )
        for g in regels
    )
    rijen = sorted(
        (i, getal(RecipeIngredient, "percentage", p), getal(RecipeIngredient, "amount_grams", a))
        for i, p, a in RecipeIngredient.objects.filter(recipe_id=werk.pk).values_list(
            "ingredient_id", "percentage", "amount_grams"
        )
    )
    gewenste_koppels = sorted(
        (
            g.child_recipe_id,
            getal(RecipeComposition, "percentage", g.percentage),
            getal(RecipeComposition, "amount_grams", g.amount_grams),
        )
        for g in koppels
    )
    koppelrijen = sorted(
        (c, getal(RecipeComposition, "percentage", p), getal(RecipeComposition, "amount_grams", a))
        for c, p, a in RecipeComposition.objects.filter(parent_recipe_id=werk.pk).values_list(
            "child_recipe_id", "percentage", "amount_grams"
        )
    )
    return gewenst == rijen and gewenste_koppels == koppelrijen


def _structuurvorm(
    werk: Recipe, tenant: Tenant, structuur: dict[str, Any], basis: Basis | None = None
) -> Vorm | None:
    """De vorm na de regels en koppels van *structuur*; None als die niets verandert."""
    from recipes.services.calc.pas_toe.opslag import structuur_vorm
    from recipes.services.recipe_components_normalize import normalize_components
    from recipes.services.recipe_create import enforce_nesting_depth_cap, validate_no_circular_ref
    from recipes.services.recipe_update import (
        _weiger_nieuwe_koppeling_zonder_hoeveelheid,
        gekoppelde_subrecepten,
        structuur_ongewijzigd,
        vorige_hoofddeegvlaggen,
    )

    regels = structuur.get("ingredient_inputs")
    if regels is None and structuur.get("component_inputs") is None:
        return None
    componenten = normalize_components(structuur.get("component_inputs") or [], tenant)
    enforce_nesting_depth_cap(componenten)
    for comp in componenten:
        if comp.child_recipe_id:
            validate_no_circular_ref(werk.pk, comp.child_recipe_id, tenant)
    if structuur.get("weiger_zonder_hoeveelheid"):
        gekoppeld = (
            {k.child_recipe_id for k in basis.koppels}
            if basis is not None
            else gekoppelde_subrecepten(werk)
        )
        _weiger_nieuwe_koppeling_zonder_hoeveelheid(componenten, gekoppeld, tenant)
    if structuur_ongewijzigd(werk, tenant, regels or [], componenten, basis):
        return None
    vlaggen = (
        {k.child_recipe_id: k.is_main_dough_ingredient for k in basis.koppels}
        if basis is not None
        else vorige_hoofddeegvlaggen(werk)
    )
    try:
        vorm, behoud = structuur_vorm(
            werk, tenant, regels or [], componenten, vlaggen, droog=True, basis=basis
        )
    except NietEenduidig as fout:
        raise NietDroog("niet eenduidig") from fout
    if behoud and basis is None:
        # Op een basis staat per regel één getal (zoals herstel schrijft): er is geen oude gram
        # die blijft, dus de vorm is de stand.
        raise NietDroog("oude grammen blijven naast een percentage staan")
    return vorm


def structuur_droog(
    werk: Recipe, tenant: Tenant, structuur: dict[str, Any], basis: Basis | None = None
) -> tuple[Stand | None, list[Any]]:
    """``update_recipe_structure`` in het geheugen: de stand (None = de tabellen, of *basis*)
    en de producten van *werk* zoals de opslag ze daarna zou zetten. *basis*: een open proef
    (R14e); *werk* is dan ``basis.recept``.

    Raises:
        NietDroog: een gewijzigd subrecept, iets nieuws aan te maken, een deeg dat niet eenduidig
            is, of alleen naam of bereidingstijd gewijzigd (geen vorm om ze aan te hangen).
        ValidationError: wat de structuuropslag weigert.
    """
    from recipes.services.productgewicht import afleidstand
    from recipes.services.recipe_create import (
        _validate_basisdeeg_constraints,
        _validate_flour_percentages,
        controleer_naam_vrij,
    )

    if structuur.get("modified_child_recipes"):
        raise NietDroog("subrecept gewijzigd")
    _validate_basisdeeg_constraints(
        structuur.get("ingredient_inputs"), structuur.get("component_inputs")
    )
    if structuur.get("ingredient_inputs"):
        _validate_flour_percentages(structuur["ingredient_inputs"])
    naam = structuur["name"]
    if naam != werk.name:
        controleer_naam_vrij(tenant, naam, behalve_pk=werk.pk)
    producten = _producten(werk, basis)
    vorm = _structuurvorm(werk, tenant, structuur, basis)
    tijd = structuur.get("prep_time_hours")
    if vorm is None:
        if naam != werk.name or tijd != werk.prep_time_hours:
            raise NietDroog("alleen naam of bereidingstijd")
        return None, producten
    stand = Stand(vorm, naam=naam, bereidingstijd=tijd)
    if werk.batch_invoer:
        _volg(recept_in_stand(werk, {werk.pk: stand}), producten, afleidstand(werk))
    return stand, producten


def productie_droog(
    werk: Recipe,
    stand: Stand | None,
    producten: list[Any] | None,
    productie: dict[str, Any],
    verlies_standaard: tuple[bool, bool],
    basis: Basis | None = None,
) -> tuple[Stand, list[Any]]:
    """``update_recipe_production`` in het geheugen, na de structuur (*stand*, *producten*).
    *basis*: een open proef (R14e); zonder structuurwijziging begint de productie op haar stand.

    Raises:
        NietDroog: een deeg dat niet eenduidig is, of oude grammen naast een percentage.
        ValidationError: wat de productieopslag weigert.
    """
    return _productie(
        werk,
        stand if stand is not None or basis is None else basis.stand,
        producten if producten is not None else _producten(werk, basis),
        verlies_standaard,
        **productie,
    )


def _productie(
    werk: Recipe,
    stand: Stand | None,
    producten: list[Any],
    verlies_standaard: tuple[bool, bool],
    default_quantity: int | None = None,
    production_loss: Decimal | None = None,
    bake_loss: Decimal | None = None,
    houd_voorraad: bool | None = None,
    uitgang: str | None = None,
    voorraad_eenheid: str | None = None,
    batch_invoer: bool | None = None,
    batch_g: Decimal | None = None,
) -> tuple[Stand, list[Any]]:
    from recipes.services.calc.pas_toe.invoer import ProductieIn
    from recipes.services.calc.pas_toe.productie import lees_vorm, productie_vorm
    from recipes.services.productgewicht import afleidstand
    from recipes.services.recipe_update import productievelden

    kop = recept_in_stand(werk, {werk.pk: stand}) if stand is not None else werk
    velden = productievelden(
        kop,
        {
            "default_quantity": default_quantity,
            "production_loss": production_loss,
            "bake_loss": bake_loss,
            "houd_voorraad": houd_voorraad,
            "uitgang": uitgang,
            "voorraad_eenheid": voorraad_eenheid,
            "batch_invoer": batch_invoer,
            "batch_g": batch_g,
        },
        verlies_standaard,
    )
    invoer = ProductieIn(
        default_quantity, production_loss, bake_loss, batch_invoer, *verlies_standaard, batch_g
    )
    try:
        begin = stand.vorm if stand is not None else lees_vorm(kop)
    except NietEenduidig as fout:
        raise NietDroog("niet eenduidig") from fout
    if stand is None and not _tabellen_zijn_de_vorm(werk, begin):
        raise NietDroog("oude grammen blijven naast een percentage staan")
    vorm, regels_mee = productie_vorm(kop, invoer, vorm=begin)
    if not regels_mee:
        # Zoals ``schrijf_vorm(alleen_recept=True)``: alleen de receptvelden, de rijen blijven.
        vorm = replace(vorm, regels=begin.regels, koppels=begin.koppels, kinderen=begin.kinderen)
    # Het vangnet voor de verbruik+stuks-invariant, op een kopie (zoals de opslag vóór schrijven).
    proef = copy.copy(kop)
    for veld in ("houd_voorraad", "uitgang", "voorraad_eenheid"):
        if veld in velden:
            setattr(proef, veld, velden[veld])
    proef.clean()
    nieuw = Stand(
        vorm,
        naam=stand.naam if stand else None,
        bereidingstijd=stand.bereidingstijd if stand else None,
    )
    na = recept_in_stand(werk, {werk.pk: nieuw})
    if vorm.per_batch and not kop.batch_invoer:
        hele_batches_droog(na, producten)
    _volg(na, producten, afleidstand(kop))
    return nieuw, producten

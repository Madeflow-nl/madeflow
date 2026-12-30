"""Massabalans-service voor SKAL/bio-traceerbaarheid (sourcing C8a).

Per bio-ingredient over een periode: hoeveel is er ingekocht (bevestigde leveringen)
versus hoeveel is er verbruikt (recept x productie), en wat zegt de laatste fysieke
telling (het ijkpunt). De massabalans toont de *richting*: meer bio verbruikt dan
ingekocht kon opleveren = rode vlag.

Read-only en fail-closed:
- **Verbruik** draait op ``REVENUE_STATUSES`` (productie + completed/kassa), NIET op
  ``PRODUCTION_STATUSES`` - anders mist het kassaverkopen (de dichtgetracede valkuil).
- **Eenheid**: een bevestigd ``netto_gewicht_g`` op de leveringsregel is het canonieke
  inkoop-gewicht (zo telt "12 stuks x 25kg" mee); anders gaat de pakbon-hoeveelheid via
  ``to_grams`` naar grammen. Een niet-massa-eenheid zonder bevestigd netto levert geen
  grammen -> het ingredient is ``meetbaar=False`` en krijgt geen verzonnen vergelijking
  (``verwacht_g``/``drift_g`` = None).
- Een omgekeerde periode (``start > end``) is een fout, geen stilzwijgend lege lijst.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from functools import partial
from typing import Any

from django.core.exceptions import ValidationError

from core.logging import get_logger
from core.models import Tenant
from products.models import Product
from recipes.models import Ingredient, Recipe
from recipes.services.calc.bereken import (
    Bestelling,
    bereken,
    plant_in_hele_batches,
    recept_van,
)
from recipes.services.calc.stand import Bron
from recipes.services.recept_versie_dag import Versiestand, met_versiegetallen, reken_met_versies
from recipes.services.recept_versie_per_dag import Dagversies, versies_per_dag
from recipes.services.recipe_import.units import to_grams
from sourcing.models import Leveringsregel, LeveringStatus, RegelSoort
from sourcing.services.massabalans_productie import (
    Dagdelen,
    gebakken_aantallen,
    gebakken_per_dag_delen,
    hele_eenheden,
    over_de_periode,
    vertrokken_grondstof,
)
from sourcing.services.massabalans_tellingen import (
    EEN_DAG,
    Stroom,
    Telling,
    Vensters,
    beginvoorraad,
    laatste_voor,
    tellingen_tot,
)
from sourcing.services.versiefouten import meld_versiefout

logger = get_logger(__name__)

# Drift-marge: hoeveel mag de getelde voorraad van de verwachte afwijken voordat het
# een signaal wordt. MVP-keuze (15-6): één vaste 5%-constante als single source of
# truth, bewust nog niet per-tenant - promotabel naar een ``Tenant``-veld zodra blijkt dat
# bakkerijen een eigen marge willen. De marge is relatief aan de doorzet (de grootste van
# ingekocht/verbruikt): een "25kg"-zak is nooit exact 25,000kg, dus de tolerantie schaalt
# met het volume dat door de balans liep, niet met de (kleine) restvoorraad.
DRIFT_MARGE_PCT = Decimal("5")


class DriftStatus:
    """De vlag die het massabalans-scherm per ingredient toont (badge + tooltip)."""

    NIET_MEETBAAR = "niet_meetbaar"  # eenheid liet zich niet naar grammen brengen
    RODE_VLAG = "rode_vlag"  # meer bio verbruikt dan ingekocht kon opleveren (verwacht < 0)
    GEEN_TELLING = "geen_telling"  # geen ijkpunt in de periode -> niets te vergelijken
    BINNEN_MARGE = "binnen_marge"  # telling klopt binnen de marge (goedaardig)
    BUITEN_MARGE = "buiten_marge"  # telling wijkt buiten de marge af -> uitleg gewenst


# De Nederlandse naam van elke drift-status - één bron, gedeeld door het scherm (badge-
# label) en de export (CSV/PDF-kolom "Status").
DRIFT_STATUS_LABEL: dict[str, str] = {
    DriftStatus.BINNEN_MARGE: "Binnen marge",
    DriftStatus.BUITEN_MARGE: "Let op",
    DriftStatus.RODE_VLAG: "Controleer",
    DriftStatus.GEEN_TELLING: "Niet geteld",
    DriftStatus.NIET_MEETBAAR: "Niet meetbaar",
}


@dataclass(frozen=True)
class MassabalansRegel:
    """De massabalans van een bio-ingredient over een periode.

    ``verwacht_g``/``drift_g`` zijn None wanneer ``meetbaar`` False is (een niet-massa-
    eenheid liet zich niet naar grammen brengen) of wanneer er geen telling is - we
    verzinnen dan geen vergelijking. ``drift_status`` is de afgeleide vlag (zie
    ``DriftStatus``) die het scherm als badge toont.
    """

    ingredient_id: int
    naam: str
    ingekocht_g: Decimal
    verbruikt_g: Decimal
    verwacht_g: Decimal | None
    geteld_g: Decimal | None
    drift_g: Decimal | None
    meetbaar: bool
    drift_status: str
    # Van telling naar telling (23 nov 2026): het begin op ``start`` en de teldatum waar het op rust,
    # en de teldatum van de vorige telling waartegen ``drift_g`` gemeten is. None = onbekend.
    begin_g: Decimal | None = None
    begin_bron: date | None = None
    drift_sinds: date | None = None


def compute_massabalans(tenant: Tenant, start: date, end: date) -> list[MassabalansRegel]:
    """Bereken de bio-massabalans per ingredient over ``[start, end]`` (inclusief).

    Fail-closed: een omgekeerde periode is een fout. Bio-scope = ingredienten die zelf
    ``is_organic`` zijn OF die op een als-bio gemarkeerde leveringsregel binnenkwamen.
    """
    if start > end:
        raise ValueError("Massabalans-periode ongeldig: start ligt na end.")

    # Delen (eigeel, eiwit) tellen bij het ingekochte ingredient (eieren) en krijgen geen
    # eigen regel: anders staat het deel rood zonder inkoop en het geheel groen met overschot.
    doelen = massabalans_doelen(tenant)
    tellingen = tellingen_tot(tenant, end, doelen)
    vensters = Vensters(lambda van, tot: stroom(tenant, van, tot, doelen))
    periode = vensters.tussen(start - EEN_DAG, end)

    scope_ids = {ing.id for ing in _bepaal_scope(tenant, set(periode.bio_ids))}
    scope_ids = {doelen.get(i, i) for i in scope_ids}
    namen = dict(
        Ingredient.objects.filter(tenant=tenant, id__in=scope_ids).values_list("id", "name")
    )
    # Zeg in de naam welke delen erin zitten ("Eieren (met eigeel, eiwit)"): wie op het
    # scherm, in de export of in het archief naar eigeel zoekt, moet het kunnen vinden.
    for doel_id, delen in _delen_per_doel(tenant, doelen).items():
        if doel_id in namen:
            namen[doel_id] = f"{namen[doel_id]} (met {', '.join(delen)})"

    regels = [
        _regel(ingredient_id, naam, tellingen.get(ingredient_id, []), start, end, vensters)
        for ingredient_id, naam in namen.items()
    ]

    regels.sort(key=lambda r: r.naam.lower())
    return regels


def stroom(tenant: Tenant, van: date, tot: date, doelen: dict[int, int]) -> Stroom:
    """Inkoop en verbruik per (doel)ingrediënt over ``[van, tot]``: één venster van de massabalans.

    Dezelfde telling als ``compute_massabalans`` (bevestigde bio-leveringen, recept x productie en
    doorverkoop), met de delen al bij hun doel opgeteld. Een leeg venster (van na tot) is leeg.
    """
    if van > tot:
        return Stroom()
    ingekocht, niet_meetbaar, bio_ids = _ingekocht_per_ingredient(tenant, van, tot)
    return Stroom(
        ingekocht=_tel_door(ingekocht, doelen),
        verbruikt=_tel_door(_verbruik_per_ingredient(tenant, van, tot), doelen),
        niet_meetbaar=frozenset(doelen.get(i, i) for i in niet_meetbaar),
        bio_ids=frozenset(bio_ids),
    )


def massabalans_doelen(tenant: Tenant) -> dict[int, int]:
    """Per deel-ingredient het ingekochte ingredient waar het in de massabalans bij telt.

    Fail-closed: alleen een doel binnen dezelfde tenant dat zelf geen deel is telt. Een keten
    of een doel van een andere bakkerij wordt genegeerd, zodat het deel zijn eigen (rode)
    regel houdt in plaats van stil te verdwijnen.
    """
    return dict(
        Ingredient.objects.filter(
            tenant=tenant,
            telt_in_massabalans_als__isnull=False,
            telt_in_massabalans_als__tenant=tenant,
            telt_in_massabalans_als__telt_in_massabalans_als__isnull=True,
        ).values_list("id", "telt_in_massabalans_als_id")
    )


def _delen_per_doel(tenant: Tenant, doelen: dict[int, int]) -> dict[int, list[str]]:
    """Per ingekocht ingredient de namen van zijn delen, kleine letters en op alfabet."""
    if not doelen:
        return {}
    deelnamen = dict(
        Ingredient.objects.filter(tenant=tenant, id__in=doelen.keys()).values_list("id", "name")
    )
    per_doel: dict[int, list[str]] = {}
    for deel_id, doel_id in doelen.items():
        per_doel.setdefault(doel_id, []).append(deelnamen[deel_id].lower())
    return {doel_id: sorted(namen) for doel_id, namen in per_doel.items()}


def _tel_door(per_ingredient: dict[int, Decimal], doelen: dict[int, int]) -> dict[int, Decimal]:
    """Tel de grammen van elk deel op bij zijn doel; het deel zelf verdwijnt uit de dict."""
    if not doelen:
        return per_ingredient
    uit: dict[int, Decimal] = {}
    for ingredient_id, grammen in per_ingredient.items():
        doel = doelen.get(ingredient_id, ingredient_id)
        uit[doel] = uit.get(doel, Decimal("0")) + grammen
    return uit


def _regel(
    ingredient_id: int,
    naam: str,
    tellingen: list[Telling],
    start: date,
    end: date,
    vensters: Vensters,
) -> MassabalansRegel:
    """Eén regel: begin + in - uit, en de laatste telling in de periode tegen de vorige.

    Zonder telling vóór de periode is het begin onbekend en is er geen verwacht; zonder ooit een
    telling komt er dus nooit een rode vlag (besluit productowner 23 nov 2026: "je zal een keer moeten
    tellen"). Een niet-meetbare regel in een gebruikt venster maakt de regel niet-meetbaar.
    """
    periode = vensters.tussen(start - EEN_DAG, end)
    ingekocht_g = periode.ingekocht.get(ingredient_id, Decimal("0"))
    verbruikt_g = periode.verbruikt.get(ingredient_id, Decimal("0"))
    niet_meetbaar = ingredient_id in periode.niet_meetbaar

    begin_g, begin_bron = beginvoorraad(ingredient_id, tellingen, start, vensters)
    if begin_bron is not None:
        niet_meetbaar |= ingredient_id in vensters.tussen(begin_bron, start - EEN_DAG).niet_meetbaar

    in_periode = [t for t in tellingen if start <= t.datum <= end]
    laatste = in_periode[-1] if in_periode else None
    vorige = laatste_voor(tellingen, laatste.datum) if laatste else None
    drift_g = verwacht_bij_telling = doorzet_g = None
    if laatste is not None and vorige is not None:
        interval = vensters.tussen(vorige.datum, laatste.datum)
        niet_meetbaar |= ingredient_id in interval.niet_meetbaar
        verwacht_bij_telling = vorige.gram + interval.netto(ingredient_id)
        drift_g = laatste.gram - verwacht_bij_telling
        doorzet_g = max(
            interval.ingekocht.get(ingredient_id, Decimal("0")),
            interval.verbruikt.get(ingredient_id, Decimal("0")),
        )

    meetbaar = not niet_meetbaar
    verwacht_g = begin_g + ingekocht_g - verbruikt_g if begin_g is not None else None
    if not meetbaar:
        begin_g = verwacht_g = drift_g = None
    return MassabalansRegel(
        ingredient_id=ingredient_id,
        naam=naam,
        ingekocht_g=ingekocht_g,
        verbruikt_g=verbruikt_g,
        verwacht_g=verwacht_g,
        geteld_g=laatste.gram if laatste else None,
        drift_g=drift_g,
        meetbaar=meetbaar,
        drift_status=_drift_status(
            meetbaar=meetbaar,
            verwacht=[v for v in (verwacht_g, verwacht_bij_telling) if v is not None],
            drift_g=drift_g,
            doorzet_g=doorzet_g,
        ),
        begin_g=begin_g,
        begin_bron=begin_bron,
        drift_sinds=vorige.datum if drift_g is not None and vorige else None,
    )


def _drift_status(
    *,
    meetbaar: bool,
    verwacht: list[Decimal],
    drift_g: Decimal | None,
    doorzet_g: Decimal | None,
) -> str:
    """Vlag de regel voor het scherm. Volgorde = van sterkst signaal naar mildst.

    De rode vlag (vanaf een telling is meer bio verbruikt dan er kon zijn) wint van een telling -
    die balans is sowieso onmogelijk. ``verwacht`` bevat alleen verwachtingen die op een telling
    rusten. De marge is relatief aan de doorzet van het laatste tellinginterval (de grootste van
    ingekocht/verbruikt), zodat een ingrediënt dat nauwelijks rondging niet meteen "buiten marge" is.
    """
    if not meetbaar:
        return DriftStatus.NIET_MEETBAAR
    if any(v < 0 for v in verwacht):
        return DriftStatus.RODE_VLAG
    if drift_g is None or doorzet_g is None:
        return DriftStatus.GEEN_TELLING
    drempel = (doorzet_g * DRIFT_MARGE_PCT / Decimal("100")).copy_abs()
    if abs(drift_g) <= drempel:
        return DriftStatus.BINNEN_MARGE
    return DriftStatus.BUITEN_MARGE


def _bepaal_scope(tenant: Tenant, bio_ingekocht_ids: set[int]) -> list[Ingredient]:
    """De bio-ingredienten die in de massabalans horen.

    Union van: ingredienten die zelf ``is_organic`` zijn (tonen altijd, ook bij 0 inkoop -
    zo komt 'meer verbruikt dan ingekocht' als rode vlag boven) en ingredienten die als bio
    binnenkwamen op een leveringsregel.
    """
    organic_ids = set(
        Ingredient.objects.filter(tenant=tenant, is_organic=True).values_list("id", flat=True)
    )
    scope_ids = organic_ids | bio_ingekocht_ids
    return list(Ingredient.objects.filter(tenant=tenant, id__in=scope_ids))


def _ingekocht_per_ingredient(
    tenant: Tenant, start: date, end: date
) -> tuple[dict[int, Decimal], set[int], set[int]]:
    """Ingekochte bio-grammen per ingredient uit BEVESTIGDE leveringen in de periode.

    Een regel telt als bio wanneer de regel zelf of het gekoppelde ingredient bio is.
    Retourneert (grammen-per-ingredient, niet-meetbare-ingredient-ids, alle-bio-ingredient-ids).
    Niet-meetbaar = minstens één bijdragende regel liet zich niet naar grammen brengen
    (niet-massa-eenheid zonder bevestigd netto) - fail-closed, geen verzonnen getal.
    Per regel bepaalt ``_regel_grammen`` de bijdrage (bevestigd netto -> anders to_grams).
    """
    regels = Leveringsregel.objects.filter(
        levering__tenant=tenant,
        levering__status=LeveringStatus.BEVESTIGD,
        levering__leveringsdatum__range=(start, end),
        ingredient__isnull=False,
        # Een rolcontainer of bezorgbijdrage is geen grondstof, ook niet als er per
        # ongeluk een ingredient aan hangt: fail-closed buiten de massabalans.
        regel_soort=RegelSoort.PRODUCT,
    ).select_related("ingredient")

    ingekocht: dict[int, Decimal] = {}
    niet_meetbaar: set[int] = set()
    bio_ids: set[int] = set()
    for regel in regels:
        ingredient = regel.ingredient
        if ingredient is None:
            continue
        if not (regel.is_organic or ingredient.is_organic):
            continue
        bio_ids.add(ingredient.id)
        grams = _regel_grammen(regel)
        if grams is None:
            niet_meetbaar.add(ingredient.id)
            continue
        ingekocht[ingredient.id] = ingekocht.get(ingredient.id, Decimal("0")) + grams
    return ingekocht, niet_meetbaar, bio_ids


def _regel_grammen(regel: Leveringsregel) -> Decimal | None:
    """De bijdragende grammen van één bevestigde leveringsregel - fail-closed.

    Bron-volgorde (strikt):
    1. een bevestigd ``netto_gewicht_g`` (>0) -> het canonieke gewicht, zo telt
       "12 stuks x 25kg = 300kg" via de bevestigde netto mee;
    2. anders de pakbon-hoeveelheid via ``to_grams`` (kg/g e.d. die zich naar massa
       laat brengen) - de bestaande regressie blijft gelijk;
    3. anders ``None`` = niet-meetbaar.

    Een onbevestigde/null netto telt nooit zelf mee: de AI-hint ``inhoud_per_stuk`` blijft
    een invul-suggestie en wordt hier bewust niet gelezen (geen verzonnen getal).
    """
    netto = regel.netto_gewicht_g
    if netto is not None and netto > 0:
        return netto
    # Nooit to_grams(""): dat valt terug op grammen, en "4" zonder eenheid is geen 4 gram.
    return to_grams(regel.hoeveelheid, regel.eenheid).grams if regel.eenheid.strip() else None


def _verbruik_per_ingredient(tenant: Tenant, start: date, end: date) -> dict[int, Decimal]:
    """Verbruikte grammen per ingredient = recept x geproduceerde hoeveelheid over de periode.

    Gebakken = per dag bestellingen + het grootste van toonbank en winkelvoorraad
    (``massabalans_productie.gebakken_per_dag``; omzetstatussen, dus ook de kassa). Elk product
    rekent via ``bereken`` zoals het werkvel (R8b2): met zijn eigen recept of, voor een variant
    zonder eigen recept, dat van zijn ouder (``recept_van``). Een product in hele batches weegt per
    dag zijn hele batches af; per stuk gaat de motor één keer over het totaal van de dagen met
    dezelfde receptversies.

    Elke dag rekent met de receptversie die die dag gold (ADR-0023, R16i deel 4a:
    ``versies_per_dag``), als stand in het geheugen; zonder versies precies zoals vóór 4a.
    """
    verkocht = vertrokken_grondstof(tenant, start, end)
    per_dag = gebakken_per_dag_delen(tenant, start, end)
    if not (verkocht or per_dag):
        return {}

    producten = {
        p.pk: p
        for p in Product.objects.filter(
            tenant=tenant, id__in=verkocht.keys() | {pid for pid, _ in per_dag}
        ).select_related("recipe", "recipe__tenant", "parent", "parent__recipe__tenant")
    }
    verbruikt: dict[int, Decimal] = {}
    for product in producten.values():
        if recept_van(product) is None:
            # Doorverkochte grondstof (zak meel): op de dag dat hij het huis uit ging, nooit
            # StockProduction (``vertrokken_grondstof``).
            _tel_doorverkoop(verbruikt, product, verkocht.get(product.pk, 0))
    for afgewogen in afgewogen_per_versie(tenant, producten, per_dag):
        for ingredient_id, grammen in afgewogen.items():
            verbruikt[ingredient_id] = verbruikt.get(ingredient_id, Decimal("0")) + grammen
    return verbruikt


def afgewogen_per_versie(
    tenant: Tenant,
    producten: dict[int, Product],
    per_dag: Mapping[tuple[int, date], int | Dagdelen],
) -> list[dict[int, Decimal]]:
    """Wat de motor afweegt voor de gebakken stuks *per_dag*, elke dag met zijn receptversies.

    *per_dag*: per (product, dag) de ``Dagdelen`` (``gebakken_per_dag_delen``), of een aantal
    (= bestellingen). Per stuk telt het gebakken aantal; in hele batches komt de toonbank eerst
    uit voorraad en wat de batches overlieten (``hele_eenheden``).

    Dagen met dezelfde versies rekenen samen (één ``reken_met_versies`` per groep, nooit per dag
    een stand opbouwen). Producten zonder recept slaat hij over.
    """
    recepten = {r.pk for r in map(recept_van, producten.values()) if r is not None}
    dagversies = versies_per_dag(tenant, recepten, {dag for _, dag in per_dag})
    groepen: dict[Dagversies, dict[int, list[Dagdelen]]] = {}
    for product_id, dag, delen in _per_product_over_de_periode(producten, per_dag, dagversies):
        groep = groepen.setdefault(dagversies.get(dag, ()), {})
        groep.setdefault(product_id, []).append(delen)

    uitkomsten: list[dict[int, Decimal]] = []
    for versies, aantallen in groepen.items():

        uitkomsten.extend(
            reken_met_versies(
                list(versies),
                partial(_afgewogen_groep, tenant, producten, aantallen),
                bij_fout=meld_versiefout,
            )
        )
    return uitkomsten


def _per_product_over_de_periode(
    producten: dict[int, Product],
    per_dag: Mapping[tuple[int, date], int | Dagdelen],
    dagversies: Mapping[date, Dagversies] | None = None,
) -> list[tuple[int, date, Dagdelen]]:
    """Per product de dagen; een product in hele batches verrekent de toonbank over de hele
    periode (``over_de_periode``) vóór de dagen in versiegroepen gaan.

    Hele batches en de batchgrootte komen per dag uit de receptversie van die dag, zoals
    ``_afgewogen`` straks afweegt (koude blik 9453906d4, herbeoordeling: huidige plaat 8 tegen een
    versie van 10 gaf 2 platen in plaats van 1). Dagen die per stuk rekenen blijven zoals ze zijn.
    """
    per_product: dict[int, list[tuple[date, Dagdelen]]] = {}
    for (product_id, dag), delen in sorted(per_dag.items()):
        if product_id in producten:
            if isinstance(delen, int):
                delen = Dagdelen(besteld=delen)
            per_product.setdefault(product_id, []).append((dag, delen))
    uit: list[tuple[int, date, Dagdelen]] = []
    for product_id, dagen in per_product.items():
        product = producten[product_id]
        recept = recept_van(product)
        if recept is None:
            uit.extend((product_id, dag, delen) for dag, delen in dagen)
            continue
        grootte = {
            dag: batchgrootte_op_dag(product, recept, (dagversies or {}).get(dag, ()))
            for dag, _ in dagen
        }
        hele = [(dag, d) for dag, d in dagen if grootte[dag]]
        uit.extend((product_id, dag, d) for dag, d in dagen if not grootte[dag])
        uit.extend((product_id, dag, d) for dag, d in over_de_periode(hele, grootte.__getitem__))
    return uit


def batchgrootte_op_dag(product: Product, recept: Recipe, versies: Dagversies) -> int | None:
    """Stuks per batch van *product* op een dag in hele batches, of None als die dag per stuk is.

    Uit de versie van *recept* die dag (``versies``, zoals ``met_versiegetallen`` en
    ``bron.recept``), anders uit de tabellen. Alleen lezen, geen query.
    """
    versie = next((v for v in versies if v.recipe_id == recept.pk), None)
    if versie is None:
        if not plant_in_hele_batches(product, recept):
            return None
        return product.stuks_per_batch or recept.default_quantity
    snapshot: dict[str, Any] = versie.snapshot or {}
    velden: dict[str, Any] = snapshot.get("recept") or {}
    rij: dict[str, Any] = next(
        (p for p in snapshot.get("producten", []) if p.get("product_id") == product.pk), {}
    )
    batch_invoer = velden.get("batch_invoer", recept.batch_invoer)
    if not (batch_invoer and rij.get("hele_batches", product.hele_batches)):
        return None
    grootte = rij.get("stuks_per_batch", product.stuks_per_batch) or velden.get(
        "default_quantity", recept.default_quantity
    )
    return int(grootte) if grootte else None


def _afgewogen_groep(
    tenant: Tenant,
    producten: dict[int, Product],
    aantallen: dict[int, list[Dagdelen]],
    stand: Versiestand | None,
) -> list[dict[int, Decimal]]:
    """Eén groep dagen: de standen één keer opgelost (``Bron``), dan elk product.

    Op de oude weg (een deeg dat niet eenduidig is, tot R7c) staan de versies binnen de
    teruggedraaide transactie in de tabellen: dan de producten vers ophalen.
    """
    if stand is not None and stand.teruggedraaid:
        producten = {
            p.pk: p
            for p in Product.objects.filter(tenant=tenant, id__in=aantallen).select_related(
                "recipe", "recipe__tenant", "parent", "parent__recipe__tenant"
            )
        }
    bron = Bron.uit(tenant.id, stand.standen) if stand is not None and stand.standen else None
    uitkomsten: list[dict[int, Decimal]] = []
    for product_id, stuks in aantallen.items():
        product = producten.get(product_id)
        recept = recept_van(product) if product is not None else None
        if product is None or recept is None:
            continue
        if stand is not None:
            product = met_versiegetallen(product, stand)
        uitkomsten.extend(_afgewogen(tenant, product, recept, stuks, bron))
    return uitkomsten


def _afgewogen(
    tenant: Tenant,
    product: Product,
    recept: Recipe,
    per_dag: list[Dagdelen],
    bron: Bron | None = None,
) -> list[dict[int, Decimal]]:
    """Wat de motor voor *product* afweegt: in hele batches per dag, per stuk over het totaal.

    *per_dag*: de ``Dagdelen`` per dag; in hele batches via ``hele_eenheden``.

    ``bron``: de receptversies van deze dagen (opgelost), of ``None`` voor de tabellen.
    Fail-closed: een recept of ouder van een andere bakkerij, een kring of een recept dat niet door
    te rekenen is telt niet, met een waarschuwing; de balans gaat door. Per stuk zonder gewicht telt
    stil niet (zoals het werkvel het weigert).
    """
    if not per_dag:
        return []
    ouder = product.parent if product.recipe_id is None else None
    if recept.tenant_id != tenant.id or (ouder is not None and ouder.tenant_id != tenant.id):
        logger.warning("massabalans_recept_andere_bakkerij", product_id=product.pk)
        return []
    op_dag = bron.recept(recept, None) if bron else recept
    hele = plant_in_hele_batches(product, op_dag)
    if not hele and product.weight_grams is None:
        return []
    if hele:
        eenheden = hele_eenheden(per_dag, product.stuks_per_batch or op_dag.default_quantity)
    else:
        eenheden = [sum(d.gebakken for d in per_dag)]
    uitkomsten: list[dict[int, Decimal]] = []
    for stuks in eenheden:
        try:
            uitkomsten.append(
                grammen_per_ingredient(recept, Bestelling(product, stuks, hele), bron)
            )
        except (ValidationError, ValueError, ArithmeticError) as exc:
            # Fail-closed: één kapot recept mag de hele massabalans niet onderuit halen.
            logger.warning(
                "massabalans_recept_niet_doorgerekend",
                product_id=product.pk,
                recipe_name=recept.name,
                error=str(exc),
            )
            return []
    return uitkomsten


def grammen_per_ingredient(
    recept: Recipe, vraag: Bestelling, standen: Bron | None = None
) -> dict[int, Decimal]:
    """Wat ``bereken`` voor *vraag* afweegt, per ingredient, geneste recepten plat opgeteld.

    ``standen``: de receptversies van de dag (``bereken``), of ``None`` voor de tabellen.

    Raises: zoals ``bereken`` (``ValidationError`` bij een weigering of andere bakkerij,
    ``ValueError`` bij een recept dat niet door te rekenen is).
    """
    grammen: dict[int, Decimal] = {}
    for component in bereken(recept, vraag, standen).components:
        for ingredient in component.ingredients:
            grammen[ingredient.ingredient_id] = (
                grammen.get(ingredient.ingredient_id, Decimal("0")) + ingredient.grams
            )
    return grammen


def _tel_doorverkoop(verbruikt: dict[int, Decimal], product: Product, qty: int) -> None:
    """Verkochte grondstof zonder recept: aantal x gewicht per stuk op het gekoppelde ingrediënt.

    Fail-closed: zonder koppeling of zonder eigen ``weight_grams`` telt er niets (geen terugval op
    het gewicht van het hoofdproduct). Een product met recept komt hier nooit (tweede laag naast
    ``valideer_koppeling``).
    """
    ingredient_id = product.effectieve_massabalans_ingredient_id
    if ingredient_id is None or qty <= 0:
        return
    if not product.weight_grams:
        logger.warning("massabalans_doorverkoop_zonder_gewicht", product_id=product.pk)
        return
    verbruikt[ingredient_id] = verbruikt.get(ingredient_id, Decimal("0")) + Decimal(
        qty * product.weight_grams
    )


def geproduceerde_aantallen(tenant: Tenant, start: date, end: date) -> dict[int, int]:
    """Gebakken aantallen per product: per dag bestellingen + max(toonbank, winkelvoorraad)."""
    return gebakken_aantallen(tenant, start, end)

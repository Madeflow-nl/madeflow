"""Trace/herleidbaarheid voor SKAL (sourcing C10).

Twee richtingen, beide puur op leveringsdatum (FIFO-aanname; geen kilo-per-lot, genoeg
voor SKAL + recall):

- **Trace terug** (product + bakdag -> ingredienten -> leveringen): welke leveringen van
  elk bio-ingredient zaten "in het venster" rond de bakdag. Conservatief (15-6):
  de dekkende levering (laatste <= bakdag) PLUS de vorige - oude voorraad kan doorlopen,
  dus bij een recall liever één lot te veel tonen dan één missen.
- **Trace vooruit** (levering -> productieperiode -> producten): in welk venster die
  voorraad de actuele was (van de leveringsdatum tot de eerstvolgende levering van
  hetzelfde ingredient), en welke producten in dat venster zijn gemaakt die het gebruiken.

Read-only en tenant-scoped. De recept-doorrekening gaat via ``bereken`` zoals de massabalans
(components -> ingredients), zodat geneste subrecepten ook worden meegenomen en de twee schermen
consistent zijn; een variant zonder eigen recept rekent met dat van zijn ouder (R8b2).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.utils import timezone

from core.models import Tenant
from products.models import Product
from recipes.models import Ingredient
from recipes.services.calc.bereken import Bestelling, recept_van
from recipes.services.calc.stand import Bron
from recipes.services.recept_versie_dag import Versiestand, met_versiegetallen, reken_met_versies
from recipes.services.recept_versie_per_dag import Dagversies, versies_per_dag
from sourcing.models import Levering, Leveringsregel, LeveringStatus
from sourcing.services.massabalans import grammen_per_ingredient, massabalans_doelen
from sourcing.services.massabalans_productie import gebakken_per_dag, vertrokken_grondstof
from sourcing.services.versiefouten import meld_versiefout

# Conservatief venster: naast de dekkende levering ook de N voorgaande tonen (oude voorraad
# kan doorlopen). 1 = dekkende + 1 vorige.
TERUG_EXTRA_LEVERINGEN = 1


@dataclass(frozen=True)
class LeveringRef:
    """Eén levering in het trace-venster van een ingredient."""

    levering_id: int
    leveringsdatum: date
    leverancier: str | None
    traceercode: str
    hoeveelheid_label: str
    dekt_bakdag: bool  # True = de dekkende levering (laatste <= bakdag); False = conservatieve buur


@dataclass(frozen=True)
class IngredientTerug:
    """Een recept-ingredient bij trace terug (leveringen alleen voor bio-ingredienten)."""

    ingredient_id: int
    naam: str
    is_organic: bool
    gram_per_stuk: Decimal
    leveringen: list[LeveringRef]


@dataclass(frozen=True)
class TraceTerug:
    """Resultaat van trace terug: per ingredient de mogelijk betrokken leveringen."""

    product_id: int
    product_naam: str
    bakdag: date
    ingredienten: list[IngredientTerug]


@dataclass(frozen=True)
class ProductRef:
    """Een product dat in het vooruit-venster is geproduceerd met het ingredient."""

    product_id: int
    naam: str
    aantal: int


@dataclass(frozen=True)
class IngredientVooruit:
    """Per bio-ingredient op de levering: het FIFO-venster + de geraakte producten."""

    ingredient_id: int
    naam: str
    venster_start: date
    venster_eind: date | None  # None = open (geen volgende levering -> tot vandaag)
    producten: list[ProductRef]


@dataclass(frozen=True)
class TraceVooruit:
    """Resultaat van trace vooruit: vanaf een levering naar de geraakte productie."""

    levering_id: int
    leveringsdatum: date
    leverancier: str | None
    traceercode: str
    ingredienten: list[IngredientVooruit]


def _hoeveelheid_label(regel: Leveringsregel) -> str:
    """Leesbare hoeveelheid van een pakbonregel ('25 kg'); leeg als onbekend."""
    if regel.hoeveelheid is None:
        return ""
    getal = format(regel.hoeveelheid.normalize(), "f").replace(".", ",")
    return f"{getal} {regel.eenheid}".strip()


def _levering_ref(regel: Leveringsregel, *, dekt: bool) -> LeveringRef:
    levering = regel.levering
    supplier = levering.supplier
    return LeveringRef(
        levering_id=levering.pk,
        leveringsdatum=levering.leveringsdatum,
        leverancier=supplier.name if supplier is not None else None,
        traceercode=levering.traceercode,
        hoeveelheid_label=_hoeveelheid_label(regel),
        dekt_bakdag=dekt,
    )


def _grammen_per_stuk(tenant: Tenant, product: Product, bakdag: date) -> dict[int, Decimal]:
    """Grammen per ingredient voor één exemplaar van het product (geneste recepten plat).

    Via ``bereken`` per stuk, met het recept van het product of van zijn ouder (``recept_van``),
    in de receptversie die op *bakdag* gold (ADR-0023, R16i deel 4a). Fail-closed: zonder recept,
    zonder gewicht, met een recept van een andere bakkerij of een recept dat niet door te rekenen
    is: leeg.
    """
    recept = recept_van(product)
    if recept is None:
        return {}
    versies = versies_per_dag(tenant, {recept.pk}, [bakdag]).get(bakdag, ())
    return reken_met_versies(
        list(versies),
        lambda stand: _per_stuk(product, stand, _bron(recept.tenant_id, stand)),
        bij_fout=meld_versiefout,
    )


def _bron(tenant_id: int, stand: Versiestand | None) -> Bron | None:
    """De standen van een groep dagen, één keer opgelost; ``None``: de tabellen."""
    return Bron.uit(tenant_id, stand.standen) if stand is not None and stand.standen else None


def _per_stuk(product: Product, stand: Versiestand | None, bron: Bron | None) -> dict[int, Decimal]:
    """Grammen per stuk van *product* in de versie *stand* (``None``: de tabellen)."""
    if stand is not None:
        if stand.teruggedraaid:
            # De oude weg (tot R7c): de versie staat binnen de teruggedraaide transactie live.
            product = Product.objects.select_related("recipe", "parent__recipe").get(
                pk=product.pk, tenant_id=product.tenant_id
            )
        product = met_versiegetallen(product, stand)
    recept = recept_van(product)
    if recept is None or product.weight_grams is None:
        return {}
    try:
        return grammen_per_ingredient(recept, Bestelling(product, 1, hele_batches=False), bron)
    except (ValidationError, ValueError, ArithmeticError):
        return {}


def _leveringen_dekkend(tenant: Tenant, ingredient_id: int, bakdag: date) -> list[LeveringRef]:
    """De dekkende levering (laatste <= bakdag) + ``TERUG_EXTRA_LEVERINGEN`` voorgaande."""
    regels = (
        Leveringsregel.objects.filter(
            ingredient_id=ingredient_id,
            levering__tenant=tenant,
            levering__status=LeveringStatus.BEVESTIGD,
            levering__leveringsdatum__lte=bakdag,
        )
        .select_related("levering", "levering__supplier")
        .order_by("-levering__leveringsdatum", "-levering__created_at")[
            : 1 + TERUG_EXTRA_LEVERINGEN
        ]
    )
    return [_levering_ref(regel, dekt=(idx == 0)) for idx, regel in enumerate(regels)]


def trace_terug(tenant: Tenant, product: Product, bakdag: date) -> TraceTerug:
    """Trace terug: per ingredient van ``product`` op ``bakdag`` de mogelijk betrokken leveringen.

    Bio-ingredienten krijgen hun leveringen-venster; niet-bio ingredienten worden wel
    getoond (transparantie) maar zonder leveringen. Bio eerst, dan op naam.
    """
    grammen = _grammen_per_stuk(tenant, product, bakdag)
    ingredienten_qs = {
        ing.id: ing for ing in Ingredient.objects.filter(tenant=tenant, id__in=grammen.keys())
    }

    # Een deel (eigeel) komt binnen als het ingekochte ingredient (eieren): zoek daar.
    doelen = massabalans_doelen(tenant)

    regels: list[IngredientTerug] = []
    for ingredient_id, gram in grammen.items():
        ingredient = ingredienten_qs.get(ingredient_id)
        if ingredient is None:
            continue
        leveringen = (
            _leveringen_dekkend(tenant, doelen.get(ingredient_id, ingredient_id), bakdag)
            if ingredient.is_organic
            else []
        )
        regels.append(
            IngredientTerug(
                ingredient_id=ingredient_id,
                naam=ingredient.name,
                is_organic=ingredient.is_organic,
                gram_per_stuk=gram,
                leveringen=leveringen,
            )
        )

    regels.sort(key=lambda r: (not r.is_organic, r.naam.lower()))
    return TraceTerug(
        product_id=product.pk, product_naam=product.name, bakdag=bakdag, ingredienten=regels
    )


def _volgende_levering_datum(tenant: Tenant, ingredient_id: int, na: date) -> date | None:
    """Leveringsdatum van de eerstvolgende bevestigde levering van het ingredient ná ``na``."""
    return (
        Leveringsregel.objects.filter(
            ingredient_id=ingredient_id,
            levering__tenant=tenant,
            levering__status=LeveringStatus.BEVESTIGD,
            levering__leveringsdatum__gt=na,
        )
        .order_by("levering__leveringsdatum")
        .values_list("levering__leveringsdatum", flat=True)
        .first()
    )


def _producten_met_ingredient(
    tenant: Tenant, ingredient_id: int, start: date, eind: date, doelen: dict[int, int]
) -> list[ProductRef]:
    """Producten in [start, eind] waarvan het recept dit ingredient bevat, plus verkochte grondstof.

    Een product zonder recept dat aan dit ingredient gekoppeld is (een zak meel,
    ``Product.massabalans_ingredient``), telt mee met wat er verkocht is, net als in de
    massabalans: op de dag dat hij het huis uit ging (``vertrokken_grondstof``), geen ``StockProduction``.
    """
    per_dag = gebakken_per_dag(tenant, start, eind)
    qty_per_product: dict[int, int] = {}
    for (product_id, _dag), aantal in per_dag.items():
        qty_per_product[product_id] = qty_per_product.get(product_id, 0) + aantal
    verkocht = vertrokken_grondstof(tenant, start, eind)
    for product_id in verkocht.keys() - qty_per_product.keys():
        qty_per_product[product_id] = verkocht[product_id]
    if not qty_per_product:
        return []

    # Ook producten die een deel van dit ingredient gebruiken (eigeel uit deze eieren).
    gezocht = {ingredient_id} | {deel for deel, doel in doelen.items() if doel == ingredient_id}

    producten = {
        p.id: p
        for p in Product.objects.filter(
            tenant=tenant, id__in=qty_per_product.keys()
        ).select_related("recipe", "parent", "parent__recipe")
    }
    gebruiken = _gebruiken(tenant, producten, per_dag, gezocht)

    refs: list[ProductRef] = []
    for product_id, qty in qty_per_product.items():
        product = producten.get(product_id)
        if product is None or qty <= 0:
            continue
        if recept_van(product) is None:
            qty = verkocht.get(product_id, 0)
            if qty <= 0 or product.effectieve_massabalans_ingredient_id not in gezocht:
                continue
        elif product_id not in gebruiken:
            continue
        refs.append(ProductRef(product_id=product_id, naam=product.name, aantal=qty))

    refs.sort(key=lambda r: r.naam.lower())
    return refs


def _gebruiken(
    tenant: Tenant,
    producten: dict[int, Product],
    per_dag: dict[tuple[int, date], int],
    gezocht: set[int],
) -> set[int]:
    """De producten met recept die op een van hun bakdagen een *gezocht* ingredient gebruikten,
    elke dag in de receptversie die toen gold (R16i deel 4a). Dagen met dezelfde versies samen."""
    met_recept = {pid: p for pid, p in producten.items() if recept_van(p) is not None}
    recepten = {r.pk for r in map(recept_van, met_recept.values()) if r is not None}
    dagversies = versies_per_dag(
        tenant, recepten, {dag for pid, dag in per_dag if pid in met_recept}
    )
    groepen: dict[Dagversies, set[int]] = {}
    for product_id, dag in per_dag:
        if product_id in met_recept:
            groepen.setdefault(dagversies.get(dag, ()), set()).add(product_id)

    gevonden: set[int] = set()
    for versies, product_ids in groepen.items():

        def zoek(stand: Versiestand | None, ids: set[int] = product_ids - gevonden) -> set[int]:
            bron = _bron(tenant.id, stand)
            return {pid for pid in ids if gezocht & _per_stuk(met_recept[pid], stand, bron).keys()}

        gevonden |= reken_met_versies(list(versies), zoek, bij_fout=meld_versiefout)
    return gevonden


def trace_vooruit(tenant: Tenant, levering: Levering) -> TraceVooruit:
    """Trace vooruit: vanaf ``levering`` per bio-ingredient het FIFO-venster + geraakte producten.

    Het venster loopt van de leveringsdatum tot de eerstvolgende levering van hetzelfde
    ingredient (of tot vandaag als die er niet is); producten met een productiedatum in dat
    venster die het ingredient gebruiken zijn mogelijk met deze voorraad gemaakt.
    """
    supplier = levering.supplier
    vandaag = timezone.localdate()
    # Eén keer per trace ophalen, niet per regel van de levering.
    doelen = massabalans_doelen(tenant)

    ingredienten: list[IngredientVooruit] = []
    for regel in levering.regels.select_related("ingredient").all():
        ingredient = regel.ingredient
        if ingredient is None or not (regel.is_organic or ingredient.is_organic):
            continue
        start = levering.leveringsdatum
        eind = _volgende_levering_datum(tenant, ingredient.id, start)
        producten = _producten_met_ingredient(tenant, ingredient.id, start, eind or vandaag, doelen)
        ingredienten.append(
            IngredientVooruit(
                ingredient_id=ingredient.id,
                naam=ingredient.name,
                venster_start=start,
                venster_eind=eind,
                producten=producten,
            )
        )

    return TraceVooruit(
        levering_id=levering.pk,
        leveringsdatum=levering.leveringsdatum,
        leverancier=supplier.name if supplier is not None else None,
        traceercode=levering.traceercode,
        ingredienten=ingredienten,
    )

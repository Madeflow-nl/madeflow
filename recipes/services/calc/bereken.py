"""Eén ingang naar de rekenmotor: ``bereken(recept, vraag)`` (ADR-0028).

De vragen zijn gesloten: ``Standaardbatch`` (het receptscherm: de batch ``Recipe.batch_g``),
``Bestelling`` (het werkvel, altijd van een product; de keuze per stuk of hele batches staat
alleen in ``bereken_product``) en ``Batch`` (een doel in grammen). Een andere bakkerij geeft een
``ValidationError`` (ADR-0008). De rekenkern leest het stuksgewicht van het recept
niet (R16f): per stuk het productgewicht, per batch ``batch_g``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.core.exceptions import ValidationError

from core.logging import get_logger
from production.services.batch_planning import BatchPlan, plan_batches
from recipes.constants import ComponentRole, Rekenwijze
from recipes.services.batch_yield import (
    plant_hele_batches,
    stuk_uit_gebakken,
    stuksgewicht_per_batch,
)
from recipes.services.calc import verlies
from recipes.services.recipe_calc import (
    CalculationResult,
    calculate,
    resolve_recipe_loss,
)

if TYPE_CHECKING:
    from products.models import Product
    from recipes.models import Recipe
    from recipes.services.calc.stand import Bron, Stand
    from recipes.services.calc.types import RecipePayload

logger = get_logger(__name__)

GEEN_STUKSGEWICHT = "Geen stuksgewicht ingesteld, receptberekening overgeslagen"
ONGELDIGE_BATCH = "Ongeldige batchgrootte, receptberekening overgeslagen"


def mislukt(recept: Recipe) -> str:
    """De waarschuwing van het werkvel als de motor een recept niet kan doorrekenen."""
    return f"Receptberekening mislukt voor '{recept.name}'"


@dataclass(frozen=True)
class Standaardbatch:
    """Het recept zoals het receptscherm het toont: één batch van ``batch_g`` gram (R5)."""


class GeenBatch(ValidationError):
    """Het recept heeft geen batch: geen ``batch_g`` en geen enkel gewicht om hem uit te vullen
    (alleen procenten). Het scherm toont dan geen grammen."""


@dataclass(frozen=True)
class Bestelling:
    """*stuks* van *product*. Zonder product bestaat er geen bestelling meer (R16f): het
    stuksgewicht van het recept is geen rekengetal; vraag ``Standaardbatch`` of per product.

    ``hele_batches``: mag het product in hele batches rekenen; of het dat doet, legt het product
    zelf vast (``Product.hele_batches``, ``plant_hele_batches``).
    """

    product: Product
    stuks: int
    hele_batches: bool = False

    def __post_init__(self) -> None:
        if self.product is None:
            raise ValidationError("Een bestelling hoort bij een product.")
        if self.stuks < 1:
            raise ValidationError("Een bestelling heeft minimaal 1 stuk.")


@dataclass(frozen=True)
class Batch:
    """Eén batch van *doel_g* gram deeg: één stuk van dat gewicht, zonder verlies.

    Zo rekenden de proefweergaven zonder stuksgewicht al (1000 g, ``PROEFGEWICHT``): de grammen
    zijn die van de motor op dat doel, aantal 1 en verlies 0 in de uitkomst.
    """

    doel_g: Decimal

    def __post_init__(self) -> None:
        if self.doel_g <= 0:
            raise ValidationError("Een batch weegt meer dan 0 gram.")


Vraag = Standaardbatch | Bestelling | Batch

# Proefgewicht zonder batch: de receptenlijst, de snelle weergave en het overzicht tonen
# percentages en hydratatie op 1000 g zonder verlies. Weg in R16, als elk recept een batch heeft.
PROEFGEWICHT = Decimal("1000")


@dataclass(frozen=True)
class Weigering:
    """Het werkvel rekent dit product niet; ``bericht`` is de waarschuwing op het werkvel."""

    bericht: str


class _Productgewicht:
    """Merkteken: reken met het gewicht van het product zelf."""


PRODUCTGEWICHT = _Productgewicht()


def verliesfactor(recept: Recipe) -> Decimal:
    """1 / ((1 - productieverlies%) x (1 - bakverlies%)), met de cascade van het recept."""
    productieverlies, bakverlies = resolve_recipe_loss(recept)
    return verlies.verliesfactor(productieverlies, bakverlies)


def plant_in_hele_batches(product: Product, recept: Recipe) -> bool:
    """Rekent *product* onder *recept* in hele batches? Eén keuze voor werkvel en productblok."""
    return plant_hele_batches(recept, product)


def recept_van(product: Product) -> Recipe | None:
    """Recept van het product zelf, of dat van de ouder voor een variant."""
    if product.recipe is not None:
        return product.recipe
    if product.parent_id and product.parent is not None:
        return product.parent.recipe
    return None


def _zelfde_bakkerij(recept: Recipe, product: Product | None) -> None:
    if product is not None and product.tenant_id != recept.tenant_id:
        raise ValidationError("Product en recept horen niet bij dezelfde bakkerij.")


def _bron(recept: Recipe, standen: Mapping[int, Stand] | Bron | None) -> tuple[Recipe, Bron | None]:
    """*recept* met de velden van zijn stand, en de opgeloste standen (geen = de tabellen).

    Een al opgeloste ``Bron`` (het werkvel rekent veel producten op dezelfde standen, R14c) gaat
    zo door, na de controle op de bakkerij.
    """
    from recipes.services.calc.stand import Bron

    if isinstance(standen, Bron):
        if standen.tenant_id != recept.tenant_id:
            raise ValidationError("Een stand hoort bij een andere bakkerij.")
        return standen.recept(recept, None), standen
    if not standen:
        return recept, None
    bron = Bron.uit(recept.tenant_id, standen)
    return bron.recept(recept, None), bron


def bereken(
    recept: Recipe, vraag: Vraag, standen: Mapping[int, Stand] | Bron | None = None
) -> CalculationResult:
    """Beantwoord *vraag* over *recept* met de rekenmotor.

    ``standen`` (R14b): per recept-id een stand in het geheugen (``calc/stand.py``) waarop
    gerekend wordt in plaats van de tabellen, voor het recept zelf en zijn subrecepten, of een al
    opgeloste ``Bron`` (massabalans, R16i deel 4a). Er wordt niets geschreven.

    Raises:
        ValidationError: andere bakkerij (ook in een stand), product van een ander recept, of een
            weigering.
        ValueError: het recept is niet door te rekenen. TypeError: onbekende vraag.
    """
    recept, bron = _bron(recept, standen)
    if isinstance(vraag, Standaardbatch):
        return _standaardbatch(recept, bron)
    if isinstance(vraag, Batch):
        return _batch(recept, vraag.doel_g, bron)
    if isinstance(vraag, Bestelling):
        return _bestelling(recept, vraag, bron)
    raise TypeError(f"Onbekende vraag aan de rekenmotor: {type(vraag).__name__}")


def grammen_per_regel(recept: Recipe) -> dict[int, Decimal]:
    """Per eigen regel de gram van de standaardbatch, op 0,01 g; leeg zonder batch of als het
    recept niet door te rekenen is. Voor lezers die naast het opgeslagen getal het berekende
    tonen (agent, export): R6 maakt de opgeslagen gram op procentregels leeg."""
    try:
        uitkomst = _standaardbatch(recept)
    except (ValueError, ArithmeticError, GeenBatch):
        return {}
    return {
        ing.regel_id: ing.grams.quantize(Decimal("0.01"))
        for comp in uitkomst.components
        if comp.recipe_id == recept.pk and not comp.parent_recipe_id
        for ing in comp.ingredients
        if ing.regel_id is not None
    }


def scherm_uitkomst(
    recept: Recipe, standen: Mapping[int, Stand] | None = None, keer: int = 1
) -> tuple[CalculationResult, bool]:
    """Wat het receptscherm doorrekent, en of het recept een batch heeft.

    Met een batch: de standaardbatch. Zonder enig gewicht (alleen procenten, geen stuksgewicht)
    het proefgewicht, voor de procenten en de structuur; het scherm toont dan geen grammen.
    ``standen``: zoals bij ``bereken``. ``keer``: N keer de batch (de weergave Nx van het scherm,
    ``rekenblad_weergave``): de motor schaalt eerst en rondt dan per regel af, zodat een gram die
    op 0,0001 g bewaard is bij Nx het getypte getal geeft (productowner 9 dec, VOOR_PO 15).

    Raises:
        ValueError: bij een kringverwijzing of een recept dat niet door te rekenen is.
    """
    recept, bron = _bron(recept, standen)
    try:
        return _standaardbatch(recept, bron, keer), True
    except GeenBatch:
        return _batch(recept, PROEFGEWICHT, bron), False


def standaardbatch_g(recept: Recipe, bron: Bron | None = None) -> Decimal | None:
    """De batch van het recept: ``batch_g``, of (nog leeg) de batch die R3 zou vullen uit de
    opgeslagen getallen (``batch_vullen``); leeg zonder enig gewicht."""
    if recept.batch_g is not None and recept.batch_g > 0:
        return Decimal(recept.batch_g)
    from recipes.services.calc.batch_vullen import batch_van_het_scherm

    return batch_van_het_scherm(recept, bron)


def _standaardbatch(recept: Recipe, bron: Bron | None = None, keer: int = 1) -> CalculationResult:
    """De motor op de batch: aantal, stuk en verlies van het recept, het doel = ``batch_g``.

    Zonder batch ``GeenBatch``. Het stuk is de batch gedeeld door verlies en aantal
    (``stuk_uit_gebakken``, exact), niet het stuksgewicht van het recept (R16f).

    De batch is de som van de regels (zoals ``pas_toe`` hem bewaart). Bij een eenduidig deeg is
    dat het doel, op de afronding per regel op 0,01 g na; bij een deeg dat niet eenduidig is (tot
    R7c: een koppel met een vast gewicht bovenop het doel) weegt doel = batch meer af. De motor is
    affien in het doel, dus een secant vindt het doel waarop de som van de regels de batch is.
    """
    batch = standaardbatch_g(recept, bron)
    if batch is None:
        raise GeenBatch("Dit recept heeft nog geen batch: vul een gewicht in.")
    batch *= keer
    productieverlies, bakverlies = resolve_recipe_loss(recept)
    aantal = recept.default_quantity or 1
    stuk = _stuk_van_de_batch(batch, productieverlies, bakverlies, aantal)

    from recipes.services.calc.integrations import compute_full_result
    from recipes.services.calc.payload_io import build_payload_from_recipe
    from recipes.services.recipe_calc import _to_legacy_result

    # De receptboom één keer uit de database; een correctie vervangt alleen het doel.
    basis = build_payload_from_recipe(
        recept, aantal, stuk, productieverlies, bakverlies, doel_deeg=batch, standen=bron
    )

    def reken(doel: Decimal | None) -> CalculationResult:
        payload = replace(basis, doel_deeg=doel)
        return _to_legacy_result(compute_full_result(payload), payload)

    uitkomst = reken(batch)
    leeg = lege_koppels(basis)

    def _som(u: CalculationResult) -> Decimal:
        return batch_som(u, leeg)

    doel_a, som_a = batch, _som(uitkomst)
    beste = (abs(som_a - batch), uitkomst)
    # Eerste stap: wat bovenop het doel komt (een vast koppel, of de afronding per regel op
    # 0,01 g) blijft vast; daarna een secant tot de som van de regels de batch is.
    doel_b = batch - (som_a - batch)
    for _ in range(_RONDES):
        if beste[0] <= _RAAK or doel_b <= 0:
            break
        kandidaat = reken(doel_b)
        som_b = _som(kandidaat)
        beste = min(beste, (abs(som_b - batch), kandidaat), key=lambda paar: paar[0])
        if som_b == som_a:
            break
        doel_a, som_a, doel_b = (
            doel_b,
            som_b,
            doel_b + (batch - som_b) * (doel_b - doel_a) / (som_b - som_a),
        )
    return beste[1]


# De afronding per regel (grammen hebben twee decimalen), en hoe vaak de secant mag bijsturen.
_RAAK = Decimal("0.005")
_RONDES = 4


def lege_koppels(payload: RecipePayload) -> frozenset[tuple[int, int]]:
    """(ouder, kind) van elk koppel zonder hoeveelheid in de boom (geen %, geen gram, geen rest).

    De motor weegt zo'n subrecept los bovenop het doel (het vangnet, tot R7c); ``pas_toe`` telt
    het niet mee in ``batch_g``. Daarom telt het ook hier niet mee in de batch.
    """
    uit: set[tuple[int, int]] = set()
    open_ = [(payload.recipe_id, k) for k in payload.components]
    while open_:
        ouder, koppel = open_.pop()
        if (
            koppel.percentage is None
            and koppel.amount_grams is None
            and koppel.koppel_rekenwijze != Rekenwijze.REST
            and koppel.role != ComponentRole.BASISDEEG
        ):
            uit.add((ouder, koppel.recipe_id))
        open_ += [(koppel.recipe_id, kind) for kind in koppel.children]
    return frozenset(uit)


def batch_som(uitkomst: CalculationResult, leeg: frozenset[tuple[int, int]]) -> Decimal:
    """De som van de regels, zonder de takken onder een koppel zonder hoeveelheid (``leeg``)."""
    buiten: set[int] = set()
    for comp in uitkomst.components:
        ouder = comp.parent_recipe_id or 0
        if (ouder, comp.recipe_id) in leeg or ouder in buiten:
            buiten.add(comp.recipe_id)
    return sum(
        (i.grams for c in uitkomst.components if c.recipe_id not in buiten for i in c.ingredients),
        Decimal(0),
    )


def _stuk_van_de_batch(
    batch: Decimal, productieverlies: Decimal, bakverlies: Decimal, aantal: int
) -> Decimal:
    """Eén stuk van de batch na het bakken: batch / verliesfactor / aantal, exact."""
    gebakken = Decimal(batch) / verlies.verliesfactor(productieverlies, bakverlies)
    return stuk_uit_gebakken(gebakken, aantal, None, exact=True)


def stuks_van_de_batch(
    recept: Recipe, stuks: int, standen: Mapping[int, Stand] | Bron | None = None
) -> CalculationResult:
    """*stuks* keer één stuk van de standaardbatch (batch / aantal deeg per stuk), met het
    verlies van het recept: de vroegere bestelling zonder product (R16f).

    Voor de lezers die per stuk van het recept tonen tot R16g/R16h (snelle weergave, geneste
    weergave, declaratie, etiket). Het stuk volgt uit ``batch_g`` (``_stuk_van_de_batch``), niet
    uit het stuksgewicht van het recept; bij een kloppend recept is dat hetzelfde getal.

    Raises:
        ValueError: geen batch, of een recept dat niet door te rekenen is.
    """
    if stuks < 1:
        raise ValidationError("Een bestelling heeft minimaal 1 stuk.")
    recept, bron = _bron(recept, standen)
    stuk = stuk_van_de_standaardbatch(recept, bron)
    if stuk is None:
        raise ValueError(f"Recipe '{recept.name}' has no batch")
    productieverlies, bakverlies = resolve_recipe_loss(recept)
    return calculate(recept, stuks, stuk, productieverlies, bakverlies, standen=bron)


def stuk_van_de_standaardbatch(
    recept: Recipe, standen: Mapping[int, Stand] | Bron | None = None
) -> Decimal | None:
    """Eén stuk van de standaardbatch: batch / verliesfactor / aantal, exact; None zonder batch.

    Voor lezers buiten de rekenkern die de motor een stuk moeten geven (rekencontrole, meting,
    R16g), in plaats van het stuksgewicht van het recept.
    """
    recept, bron = _bron(recept, standen)
    batch = standaardbatch_g(recept, bron)
    if batch is None:
        return None
    productieverlies, bakverlies = resolve_recipe_loss(recept)
    return _stuk_van_de_batch(batch, productieverlies, bakverlies, recept.default_quantity or 1)


def heeft_batch(recept: Recipe, standen: Mapping[int, Stand] | Bron | None = None) -> bool:
    """Heeft *recept* een batch (``batch_g``, of af te leiden zoals het scherm)? De poort voor
    lezers die vroeger op het stuksgewicht van het recept keken (R16g)."""
    recept, bron = _bron(recept, standen)
    return standaardbatch_g(recept, bron) is not None


def _batch(recept: Recipe, doel_g: Decimal, bron: Bron | None = None) -> CalculationResult:
    return calculate(recept, 1, doel_g, Decimal("0"), Decimal("0"), standen=bron)


def _bestelling(recept: Recipe, vraag: Bestelling, bron: Bron | None = None) -> CalculationResult:
    _zelfde_bakkerij(recept, vraag.product)
    eigen = recept_van(vraag.product)
    if eigen is None or eigen.pk != recept.pk:
        raise ValidationError("Dit product rekent niet met dit recept.")
    uitkomst = _bereken_product(
        vraag.product, vraag.stuks, hele_batches=vraag.hele_batches, bron=bron
    )
    if isinstance(uitkomst, Weigering):
        raise ValidationError(uitkomst.bericht)
    if uitkomst is None:
        raise ValidationError("Dit product heeft geen recept.")
    return uitkomst[0]


def bereken_product(
    product: Product,
    stuks: int,
    *,
    hele_batches: bool,
    gewicht: int | None | _Productgewicht = PRODUCTGEWICHT,
    rekenaar: Callable[..., CalculationResult] | None = None,
    standen: Mapping[int, Stand] | Bron | None = None,
) -> tuple[CalculationResult, BatchPlan | None] | Weigering | None:
    """Wat het werkvel voor *stuks* van *product* afweegt, en in hele batches het batchplan.

    ``gewicht``: het gewicht per stuk waarmee per stuk gerekend wordt; standaard dat van het
    product. Het werkvel geeft het gewicht uit zijn context of uit de geplande receptversie mee
    (``None`` = geen gewicht: de waarschuwing van het werkvel).
    ``rekenaar``: alleen voor tests (spion op de motor). ``standen``: zoals bij ``bereken``, of een
    al opgeloste ``Bron``; de getallen van het product (gewicht, stuks per batch, hele batches)
    blijven die van *product*.

    Returns:
        ``None`` als het product geen recept heeft, een ``Weigering`` met de waarschuwing van het
        werkvel, anders de uitkomst en (bij hele batches) het batchplan.

    Raises:
        ValidationError: het recept van het product (of een stand) hoort bij een andere bakkerij.
    """
    recept = recept_van(product)
    if recept is None:
        return None
    _zelfde_bakkerij(recept, product)
    return _bereken_product(
        product,
        stuks,
        hele_batches=hele_batches,
        gewicht=gewicht,
        rekenaar=rekenaar,
        bron=_bron(recept, standen)[1],
    )


def stuks_over_dagen(
    product: Product,
    per_dag: Iterable[int],
    *,
    hele_batches: bool,
    standen: Mapping[int, Stand] | Bron | None = None,
) -> int:
    """Het aantal voor ``bereken_product`` over meerdere dagen.

    In hele batches rondt elke dag apart af, zoals het werkvel van die dag (di 3 + do 5 bij een plaat
    van 42 zijn 2 platen, niet 1; koude blik dff5e9997, laag 4). De som is dan een veelvoud van de
    batch, dus ``bereken_product`` plant precies die batches. Per stuk: de som.
    """
    dagen = [q for q in per_dag if q > 0]
    recept = recept_van(product)
    if recept is None or not hele_batches:
        return sum(dagen)
    bron = _bron(recept, standen)[1]
    if bron is not None:
        recept = bron.recept(recept, None)
    grootte = product.stuks_per_batch or recept.default_quantity
    if not plant_in_hele_batches(product, recept) or not grootte or grootte < 1:
        return sum(dagen)
    return sum(
        plan_batches(required_quantity=q, batch_size=grootte).planned_quantity for q in dagen
    )


def _bereken_product(
    product: Product,
    stuks: int,
    *,
    hele_batches: bool,
    gewicht: int | None | _Productgewicht = PRODUCTGEWICHT,
    rekenaar: Callable[..., CalculationResult] | None = None,
    bron: Bron | None = None,
) -> tuple[CalculationResult, BatchPlan | None] | Weigering | None:
    """``bereken_product`` met de standen al opgelost (``Bron``)."""
    recept = recept_van(product)
    if recept is None:
        return None
    if bron is not None:
        recept = bron.recept(recept, None)
    stuksgewicht = product.weight_grams if isinstance(gewicht, _Productgewicht) else gewicht
    invoer = _invoer(product, recept, stuks, hele_batches, stuksgewicht)
    if isinstance(invoer, Weigering):
        return invoer
    aantal, stuk, batchplan = invoer
    try:
        productieverlies, bakverlies = resolve_recipe_loss(recept)
        # Alleen met standen het extra argument: een spion in de tests kent het niet.
        extra: dict[str, Any] = {} if bron is None else {"standen": bron}
        uitkomst = (rekenaar or calculate)(
            recipe=recept,
            quantity=aantal,
            stuksgewicht=stuk,
            production_loss=productieverlies,
            bake_loss=bakverlies,
            **extra,
        )
    except ValueError as exc:
        logger.warning(
            "recipe_calculation_failed",
            product_name=product.name,
            recipe_name=recept.name,
            error=str(exc),
        )
        return Weigering(mislukt(recept))
    return uitkomst, batchplan


def _invoer(
    product: Product,
    recept: Recipe,
    stuks: int,
    hele_batches: bool,
    gewicht: int | None,
) -> tuple[int, Decimal, BatchPlan | None] | Weigering:
    """Aantal, gewicht per stuk en batchplan voor de motor (per stuk of in hele batches)."""
    batch = hele_batches and plant_in_hele_batches(product, recept)
    # Per stuk het gewicht van het product zelf. Zonder eigen aantal per batch blijft het ook bij
    # hele batches nodig, zoals vóór deel A (een product zonder gewicht werd overgeslagen).
    if (not batch or product.stuks_per_batch is None) and gewicht is None:
        return Weigering(GEEN_STUKSGEWICHT)
    if not batch:
        return stuks, Decimal(str(gewicht)), None
    try:
        batchplan = plan_batches(
            required_quantity=stuks,
            batch_size=product.stuks_per_batch or recept.default_quantity,
        )
    except ValueError:
        return Weigering(ONGELDIGE_BATCH)
    try:
        # Exact: hele batches geven zo precies de batch terug (R16f, zonder het afgeronde stuk).
        stuksgewicht = stuksgewicht_per_batch(recept, product.stuks_per_batch, exact=True)
    except ValueError:
        return Weigering(mislukt(recept))
    return batchplan.planned_quantity, stuksgewicht, batchplan

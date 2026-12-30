"""De producten van een recept op het rekenblad: wat één keer het recept per product oplevert.

Het blok "Wat maak je per keer" op het receptscherm (PLAN_RECEPT_STUK_OF_BATCH deel B) toont
per product de stuks en de gewichten. Die getallen komen van hier, met dezelfde functie als
het werkvel (``calc/bereken.py``: ``plant_in_hele_batches``, ``verliesfactor``), zodat scherm en
werkvel niet uiteen kunnen lopen. Het scherm rekent ze niet zelf uit (ADR-0027).

- **Per batch**: een product dat in hele batches rekent (``Product.hele_batches``, vastgelegd bij
  koppelen; COMMIT_R14a) haalt zijn eigen aantal (``Product.stuks_per_batch``) of dat van het
  recept uit één keer het recept, en het stuksgewicht volgt. De andere rekenen per stuk met hun
  eigen gewicht, zoals het werkvel (``plant_hele_batches``).
- **Per stuk**: elk product weegt zijn eigen gewicht (``Product.weight_grams``); het deeg
  volgt de bestellingen. Wat je per stuk afweegt komt van de rekenmotor (``bereken`` met een
  bestelling van één stuk), en ``uit_batch`` zegt hoeveel stuks er uit de batch van het recept
  (``batch_g``) gaan (COMMIT_R16b): "uit deze batch: N stuks".

Een variant (``Product.parent``) gebruikt het recept van zijn ouder en staat er ook in
(besluit 3a, 5 dec 2026).
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING, Any

from django.db.models import Q

from recipes.services.batch_yield import gebakken_per_batch, stuksgewicht_per_batch
from recipes.services.calc.bereken import Bestelling, bereken, plant_in_hele_batches
from recipes.services.calc.bereken import verliesfactor as verliesfactor

if TYPE_CHECKING:
    from recipes.models import Recipe
    from recipes.services.calc.stand import Stand

_Q01 = Decimal("0.01")


def _gram(waarde: Decimal | int | None) -> float | None:
    if waarde is None:
        return None
    return float(Decimal(waarde).quantize(_Q01, rounding=ROUND_HALF_UP))


def gekoppelde_producten(recipe: Recipe) -> list[Any]:
    """Actieve producten met dit recept, plus de actieve varianten die het van hun ouder lenen.

    Eén query. Volgorde: op naam, een variant direct na zijn ouder.
    """
    from products.models import Product

    rijen = list(
        Product.objects.filter(tenant_id=recipe.tenant_id, is_active=True)
        .filter(
            Q(recipe=recipe) | Q(recipe__isnull=True, parent__recipe=recipe, parent__is_active=True)
        )
        .select_related("parent")
        .order_by("name", "pk")
    )
    ouders = [p for p in rijen if p.recipe_id == recipe.pk]
    kinderen: dict[int, list[Any]] = {}
    for p in rijen:
        if p.recipe_id != recipe.pk and p.parent_id is not None:
            kinderen.setdefault(p.parent_id, []).append(p)
    volgorde: list[Any] = []
    for ouder in ouders:
        volgorde.append(ouder)
        volgorde.extend(kinderen.pop(ouder.pk, []))
    # Een variant waarvan de ouder zelf een ander recept heeft komt hier niet (filter); een
    # variant met een eigen recept ook niet. Wat overblijft (ouder niet in de lijst) achteraan.
    for rest in kinderen.values():
        volgorde.extend(rest)
    return volgorde


def _regel_per_batch(recipe: Recipe, product: Any, factor: Decimal) -> dict[str, Any]:
    stuks = product.stuks_per_batch or recipe.default_quantity or None
    try:
        gebakken: Decimal | None = stuksgewicht_per_batch(recipe, product.stuks_per_batch)
    except ValueError:
        gebakken = None
    return {
        "stuks": stuks,
        "stuks_eigen": product.stuks_per_batch,
        "gebakken": _gram(gebakken),
        "afwegen": _gram(gebakken * factor) if gebakken is not None else None,
    }


def stuks_uit_batch(recipe: Recipe, product: Any) -> int | None:
    """Hoeveel stuks van *product* er uit één batch gaan, uitgerekend uit zijn eigen gewicht.

    Voor een product dat per stuk rekent onder een recept per batch: het gebakken gewicht van
    één batch (``batch_g`` / verliesfactor, R16f) gedeeld door het productgewicht, naar
    beneden afgerond. Alleen ter informatie op het scherm (productowner 6 dec 2026: "als je een product
    koppelt staat er toch een gewicht in en dus aantal stuks?"); de productie rekent voor zo'n
    product per besteld stuk. None zonder gewicht of zonder deeg.
    """
    gewicht = product.weight_grams
    if not recipe.batch_invoer or not gewicht or gewicht <= 0:
        return None
    batch = gebakken_per_batch(recipe)
    if batch is None:
        return None
    # Een haar onder een heel aantal (afronding van het stuksgewicht) telt als dat aantal.
    stuks = int(batch / Decimal(gewicht) + Decimal("0.02"))
    return stuks if stuks >= 1 else None


def deeg_per_stuk(
    recipe: Recipe, product: Any, standen: Mapping[int, Stand] | None = None
) -> Decimal | None:
    """Wat het werkvel voor één stuk van *product* afweegt: ``bereken`` met een bestelling van
    één stuk (niet in hele batches). None zonder productgewicht of als de motor weigert."""
    from django.core.exceptions import ValidationError

    gewicht = product.weight_grams
    if gewicht is None or gewicht <= 0:
        return None
    try:
        uitkomst = bereken(recipe, Bestelling(product, 1, hele_batches=False), standen)
    except (ValidationError, ValueError):
        return None
    return uitkomst.total_dough_weight


def stuks_uit_deeg(batch_g: Decimal | None, afwegen: Decimal | float | None) -> int | None:
    """Hoeveel hele stuks van *afwegen* gram deeg er uit een batch van *batch_g* gaan (naar
    beneden afgerond); None zonder batch, zonder gewicht of als er geen heel stuk uit gaat."""
    if not batch_g or not afwegen or afwegen <= 0:
        return None
    # Een haar onder een heel aantal (afronding van het deeg per stuk) telt als dat aantal.
    stuks = int(Decimal(str(batch_g)) / Decimal(str(afwegen)) + Decimal("0.02"))
    return stuks if stuks >= 1 else None


def _regel_per_stuk(
    recipe: Recipe, product: Any, standen: Mapping[int, Stand] | None
) -> dict[str, Any]:
    gewicht = product.weight_grams
    heeft = gewicht is not None and gewicht > 0
    afwegen = deeg_per_stuk(recipe, product, standen) if heeft else None
    return {
        "stuks": None,
        # Keuze b (product houdt zijn gewicht, klikproef 10 dec 2026): het getypte aantal per batch
        # blijft zichtbaar; de productie rekent per stuk, ``uit_batch`` is de informatie ernaast.
        "stuks_eigen": product.stuks_per_batch if recipe.batch_invoer else None,
        "gebakken": _gram(gewicht) if heeft else None,
        "afwegen": _gram(afwegen),
    }


def met_getallen(product: Any, getallen: Mapping[str, Any] | None) -> Any:
    """*product* met stuks per batch, gewicht en hele batches van een versie (een kopie in het
    geheugen, nooit opgeslagen); ``hele_batches`` alleen als de versie het kent (R14a)."""
    if not getallen:
        return product
    kopie = copy.copy(product)
    for veld in ("stuks_per_batch", "weight_grams", "hele_batches"):
        if veld in getallen:
            setattr(kopie, veld, getallen[veld])
    return kopie


def rekenblad_producten(
    recipe: Recipe,
    getallen: Mapping[int, Mapping[str, Any]] | None = None,
    standen: Mapping[int, Stand] | None = None,
) -> list[dict[str, Any]]:
    """Per gekoppeld product wat het blok toont, in de volgorde van ``gekoppelde_producten``.

    ``getallen``: per product-id de getallen van een versie of proef (``met_getallen``), zonder
    te schrijven (R14d). ``standen``: de stand waarop het rekenblad rekent (zoals ``bereken``),
    voor het deeg per stuk.

    ``uit_batch``: bij een recept per stuk hoeveel stuks van elk product uit de batch van het
    recept gaan (batch / deeg per stuk, R16b); bij een recept per batch alleen voor een product
    dat toch per stuk rekent (``stuks_uit_batch``).

    ``gewicht`` is het opgeslagen productgewicht (``weight_grams``), ``gebakken`` en
    ``afwegen`` het stuksgewicht waar productie mee rekent, na en voor het bakken. Per batch
    zonder batch (nog geen grammen) blijven die leeg. ``verlies_pct`` is het verlies waarmee
    ``afwegen`` uit ``gebakken`` volgt, als percentage van het deeg: afwegen = gebakken /
    (1 - verlies) (besluit productowner 10 dec 2026, "2a"; 15 % ingesteld toont 15 %), op 0,1, zodat het
    blok verkoop, verlies en afwegen naast elkaar toont zonder zelf te rekenen (productowner 9 dec 2026).
    """
    factor = verliesfactor(recipe)
    verlies_pct = float(((1 - 1 / factor) * 100).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))
    producten = [met_getallen(p, (getallen or {}).get(p.pk)) for p in gekoppelde_producten(recipe)]
    uit: list[dict[str, Any]] = []
    for product in producten:
        hele_batches = plant_in_hele_batches(product, recipe)
        if hele_batches:
            regel = _regel_per_batch(recipe, product, factor)
            uit_batch = None
        else:
            regel = _regel_per_stuk(recipe, product, standen)
            uit_batch = (
                stuks_uit_batch(recipe, product)
                if recipe.batch_invoer
                else stuks_uit_deeg(recipe.batch_g, regel["afwegen"])
            )
        keuze = None
        if hele_batches and product.weight_grams and regel["gebakken"] is not None:
            hele_grammen = int(
                Decimal(str(regel["gebakken"])).quantize(Decimal("1"), ROUND_HALF_UP)
            )
            if product.weight_grams != hele_grammen:
                # De batch geeft een ander gewicht per stuk dan het product heeft: de bakker kiest
                # (besluit productowner 10 dec 2026), niets verandert stil. ``stuks_voorstel``: de stuks
                # uit één batch bij het gewicht van het product.
                keuze = {
                    "gewicht": _gram(product.weight_grams),
                    "batch_gewicht": hele_grammen,
                    "stuks_voorstel": stuks_uit_batch(recipe, product),
                }
        uit.append(
            {
                "id": product.pk,
                "naam": product.name,
                "gewicht_keuze": keuze,
                "variant_van": product.parent_id if product.recipe_id != recipe.pk else None,
                "gewicht": _gram(product.weight_grams),
                # Bij een recept per batch: dit product rekent toch per stuk (geen eigen aantal
                # naast andere producten, of een variant zonder eigen aantal).
                "per_stuk": bool(recipe.batch_invoer) and not hele_batches,
                # Per stuk, of zo'n product per stuk onder een batch: hoeveel er met dat gewicht
                # uit één batch gaan (ter informatie; productie rekent per besteld stuk).
                "uit_batch": uit_batch,
                "verlies_pct": verlies_pct,
                **regel,
            }
        )
    return uit

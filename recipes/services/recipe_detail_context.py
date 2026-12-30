"""Read-only detail-context voor het recept-detail-scherm.

Bundelt de zijpaneel-data van het detail-antwoord op één plek: allergenen-
samenvatting (bestaande aggregatie), gebruikt-in (actieve parent-recepten en
actieve producten) en kostprijs-totalen (engine leidend). Geen writes.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING, Any

from core.allergen_labels import allergeen_label
from recipes.models import RecipeComposition
from recipes.services.calc.verlies import verliesfactor
from recipes.services.recipe_allergens import aggregate_recipe_allergens
from recipes.services.recipe_calc import CalculationResult, resolve_recipe_loss
from recipes.services.rekenblad_producten import gekoppelde_producten
from recipes.services.sync_products import declaratie_mist

if TYPE_CHECKING:
    from core.models import Tenant
    from recipes.models import Recipe


def recipe_detail_context(
    recipe: Recipe, tenant: Tenant, standen: Any = None, lezer: Any = None
) -> dict[str, Any]:
    """Zijpaneel-context voor een recept, klaar voor het detail-antwoord.

    ``standen`` en ``lezer`` (R14e): een versie in het geheugen (``versie_lezen``); de berekening
    rekent op de standen, de allergenen lezen de rijen via de lezer. Leeg = de tabellen.

    Waarheids-contract:
    - ``aggregated_allergens`` / ``allergen_missing_ingredients``: exact de
      output van ``aggregate_recipe_allergens`` (recursief over subrecepten).
    - ``ingredients_aanvullen``: ingrediënten (hele receptboom) waarvan de allergenen nog niemand
      bevestigde, met wat er openstaat; voedt de melding "N ingrediënten nog aanvullen".
    - ``linked_products``: actieve producten van deze tenant met dit recept
      gekoppeld (id, name, sku, weight_grams, parent_id), gesorteerd op naam.
    - ``used_in``: actieve parent-recepten van deze tenant die dit recept als
      subrecept gebruiken (gesorteerd op naam; uniek per parent door de
      unique-constraint op parent+child) plus dezelfde producten als
      ``linked_products`` (id, name).
    - ``cost_summary``: grondstofkosten via de engine voor de batch van het recept, per kilo deeg
      en per gekoppeld product per stuk (R16a), of None als het recept geen batch heeft of alle
      prijzen ontbreken (fail-closed, nooit een exception naar de caller).
    - ``hydration_summary``: de hydratatie van de motor (werkend water door al
      het meel over de hele boom, zonder weekwater, R7b), uit dezelfde
      engine-batch-calc als de kostprijs; None zonder batch, meel of
      water (geen deling door nul, geen 500).

    Voegt bovenop de bestaande aggregaties exact 2 queries toe (parents +
    producten), onafhankelijk van nesting-diepte;
    bewaakt door de flatness-test in
    ``recipes/tests/test_services_recipe_detail_context.py``.
    """
    # audit: geen gebruikersactie - read-only aggregatie
    allergen_data = aggregate_recipe_allergens(recipe, lezer)

    parent_rows = (
        RecipeComposition.objects.filter(
            child_recipe=recipe,
            parent_recipe__tenant=tenant,
            parent_recipe__is_active=True,
        )
        .select_related("parent_recipe")
        .order_by("parent_recipe__name")
    )
    used_in_recipes = [
        # De rol: een recept dat alleen als basisdeeg dient is geen voordeeg (kop.js isVoordeeg).
        {"id": row.parent_recipe_id, "name": row.parent_recipe.name, "rol": row.role}
        for row in parent_rows
    ]

    products = list(
        recipe.products.filter(tenant=tenant, is_active=True)
        .order_by("name")
        .values("id", "name", "sku", "weight_grams", "parent_id")
    )

    calc = _batch_calc(recipe, standen)

    return {
        "aggregated_allergens": [
            {**a, "label": allergeen_label(a["code"])} for a in allergen_data["allergens"]
        ],
        "allergen_missing_ingredients": allergen_data["missing"],
        "ingredients_aanvullen": allergen_data["unconfirmed"],
        "linked_products": products,
        # Eigen declaratietekst die een nieuw allergeen mogelijk niet noemt (productowner 10 dec, "1a").
        "declaratie_mist": [
            {**p, "allergenen": [allergeen_label(c) for c in p["allergenen"]]}
            for p in declaratie_mist(recipe)
        ],
        "used_in": {
            "recipes": used_in_recipes,
            # Met de varianten die het recept van hun ouder lenen, zoals "Wat maak je per keer"
            # (klikproef 9 dec, de productowner "4a": Desembrood toonde 3 producten en "1 product").
            "products": [{"id": p.id, "name": p.name} for p in gekoppelde_producten(recipe)],
        },
        "cost_summary": _cost_summary(recipe, calc, products),
        "hydration_summary": _hydration_summary(calc),
    }


def _batch_calc(recipe: Recipe, standen: Any = None) -> CalculationResult | None:
    """Eén engine-batch-calc, gedeeld door kostprijs en hydratatie (None-veilig).

    Dezelfde batch als het scherm (``bereken(recept, Standaardbatch())``, ADR-0028). Met aantal x stuksgewicht toonde "Grondstoffen per batch" bij een "1 stuk"-recept
    (Basque 5250 g, 1 x 525 g) de kosten van één stuk naast een lijst van 5250 g (koude blik
    ecee1cee7, M3).
    """
    from recipes.services.calc.bereken import GeenBatch, Standaardbatch, bereken

    # Zonder batch (alleen procenten, geen stuksgewicht) weigert ``bereken`` met ``GeenBatch``;
    # een stuksgewicht is niet meer nodig (R16a).
    try:
        return bereken(recipe, Standaardbatch(), standen)
    except (GeenBatch, ValueError, ArithmeticError):
        return None


def _kosten_per_stuk(
    recipe: Recipe, calc: CalculationResult, gewicht: int | Decimal | None
) -> Decimal | None:
    """Kosten van één stuk van *gewicht* gram: zijn deeg (gewicht x verlies) als deel van de batch.

    P2 (R16a): het gewicht is dat van het product, niet meer het stuksgewicht van het recept.
    Gelijk aan ``bereken(recept, Bestelling(product, 1, hele_batches=False)).total_cost`` op 0,01
    euro. Zonder gewicht leeg, nooit 0 euro.
    """
    if calc.total_cost is None or not gewicht or calc.total_dough_weight <= 0:
        return None
    productieverlies, bakverlies = resolve_recipe_loss(recipe)
    stuk_deeg = Decimal(gewicht) * verliesfactor(productieverlies, bakverlies)
    return (calc.total_cost * stuk_deeg / calc.total_dough_weight).quantize(Decimal("0.01"))


def _gekoppelde_producten(recipe: Recipe) -> Sequence[Mapping[str, Any]]:
    """De actieve producten van dit recept (id, naam, gewicht), zoals ``linked_products``."""
    return list(
        recipe.products.filter(tenant_id=recipe.tenant_id, is_active=True)
        .order_by("name")
        .values("id", "name", "weight_grams")
    )


def _cost_summary(
    recipe: Recipe,
    calc: CalculationResult | None,
    producten: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Kostprijs per batch, per kilo deeg en per gekoppeld product per stuk via de engine.

    None als het recept geen batch heeft of geen enkel ingrediënt een prijs heeft; ingrediënten
    zonder prijs staan in ``missing_ingredients`` (de som is dan een ondergrens). ``per_product``
    (R16a): per actief gekoppeld product zijn kosten per stuk op zijn eigen gewicht (leeg zonder
    gewicht). ``cost_per_piece`` alleen nog bij precies één product (overgang voor het zijpaneel);
    zonder product is er geen "per stuk". ``producten``: de gekoppelde producten als de aanroeper
    ze al heeft (anders één query).
    """
    if calc is None or calc.total_cost is None:
        return None
    missing = list(calc.missing_cost_ingredients)
    if calc.total_cost <= 0:
        # Een prijs van 0 telt ook als ontbrekend (bijv. leeg gelaten in de modal Nieuw ingrediënt).
        for comp in calc.components:
            for ing in comp.ingredients:
                if not ing.cost_per_kg and ing.ingredient_name not in missing:
                    missing.append(ing.ingredient_name)
        # Geen enkele bruikbare prijs: geen "€ 0,00" tonen alsof het niets kost (proef als Ruben,
        # 6 dec 2026, M3), maar welke prijzen ontbreken.
        return {"geen_kostprijs": True, "missing_ingredients": missing}
    if producten is None:
        producten = _gekoppelde_producten(recipe)
    per_product = [
        {
            "id": p["id"],
            "name": p["name"],
            "weight_grams": p["weight_grams"],
            "cost_per_piece": _tekst(_kosten_per_stuk(recipe, calc, p["weight_grams"])),
        }
        for p in producten
    ]
    per_kg = (
        (calc.total_cost * 1000 / calc.total_dough_weight).quantize(Decimal("0.01"))
        if calc.total_dough_weight > 0
        else None
    )
    return {
        "geen_kostprijs": False,
        "batch_cost": str(calc.total_cost),
        "cost_per_kg": _tekst(per_kg),
        "per_product": per_product,
        "cost_per_piece": per_product[0]["cost_per_piece"] if len(per_product) == 1 else None,
        "quantity": recipe.default_quantity or 1,
        # De batch waar "per batch" over gaat, in grammen deeg (aantal x stuk x verlies, of per batch de getypte grammen).
        "doel_deeg": str(calc.total_dough_weight),
        "missing_ingredients": missing,
    }


def _tekst(bedrag: Decimal | None) -> str | None:
    return str(bedrag) if bedrag is not None else None


def _hydration_summary(calc: CalculationResult | None) -> dict[str, Any] | None:
    """Hydratatie zoals de motor hem uitrekent: werkend water / meel over de hele boom (R7b).

    Het getal is ``calc.total_hydration`` (weekwater telt niet mee, subrecept-water wel); hier
    alleen het weekwater in grammen ernaast. None zonder calc, meel of water (geen deling door nul).
    """
    if calc is None or calc.total_hydration is None or calc.total_water_weight <= 0:
        return None
    weekwater = sum(
        (ing.grams for comp in calc.components for ing in comp.ingredients if ing.is_weekwater),
        Decimal("0"),
    )
    return {
        "percentage": str(calc.total_hydration),
        "weekwater_grams": str(weekwater.quantize(Decimal("1"), rounding=ROUND_HALF_UP)),
        "has_weekwater": weekwater > 0,
    }

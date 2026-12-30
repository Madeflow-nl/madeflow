"""
Bulk-sync recipe data (ingredients, allergens, nutrition) to linked products.

Reuses existing server-side logic from recipe_declarations, recipe_allergens,
and recipe_calc — no duplication of sync logic.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import cache, partial
from typing import TYPE_CHECKING, Any

from django.utils import timezone
from django.utils.html import strip_tags

from recipes.services.calc.bereken import GeenBatch, Standaardbatch, bereken, stuks_van_de_batch
from recipes.services.recipe_allergens import aggregate_recipe_allergens
from recipes.services.recipe_declarations import (
    generate_ingredient_declaration,
    generate_ingredient_declaration_from_percentages,
)

if TYPE_CHECKING:
    from recipes.models import Recipe
    from recipes.services.recipe_calc import CalculationResult


_NUTRITION_FIELDS = (
    "energy_kj",
    "fat",
    "saturated_fat",
    "carbohydrates",
    "sugars",
    "protein",
    "salt",
)


@dataclass
class SyncResult:
    """Result of syncing a recipe to its linked products."""

    synced_count: int
    product_names: list[str]


def sync_recipe_to_products(recipe: Recipe, *, only_synced: bool = False) -> SyncResult:
    """Sync ingredients_text, allergens, and nutrition from recipe to all linked products.

    Uses the same logic as the per-product sync popup:
    - ingredients_text: weight-based declaration (fallback to percentage-based)
    - allergens: aggregated from all recipe ingredients (recursive)
    - nutrition: 7 Big-7 fields from recipe calculation

    Let op: alle drie de blokken worden onvoorwaardelijk overschreven. Een product dat de
    bakker nooit synchroniseerde (``recipe_synced_at`` leeg) heeft mogelijk handmatige
    ingrediententekst of allergenen; ``only_synced=True`` slaat die over, zodat een bulk-run
    (het ``fill_nutrition``-command) geen handwerk wegschrijft.

    Args:
        recipe: Recipe instance (must be tenant-scoped by caller).
        only_synced: alleen producten die al eerder gesynchroniseerd zijn.

    Returns:
        SyncResult with count and product names.
    """
    from products.models import Product

    # tenant-unscoped: gescoopt via recipe-FK (recipe is tenant-bound)
    queryset = Product.objects.filter(recipe=recipe)
    if only_synced:
        queryset = queryset.filter(recipe_synced_at__isnull=False)
    products = list(queryset.order_by("name"))
    if not products:
        return SyncResult(synced_count=0, product_names=[])

    # ── Ingredients text (same path as recipe_search view) ──
    ingredients_text = _build_ingredients_text(recipe)

    # ── Allergens ──
    allergen_data = aggregate_recipe_allergens(recipe)
    allergen_codes = [a["code"] for a in allergen_data["allergens"]]

    # ── Nutrition ──
    nutrition = _build_nutrition(recipe)

    # ── Apply to all products ──
    now = timezone.now()
    for product in products:
        product.ingredients_text = ingredients_text
        product.recipe_ingredients_text = ingredients_text
        product.allergenen_buiten_tekst = []
        product.allergens = allergen_codes
        for field in _NUTRITION_FIELDS:
            setattr(product, field, nutrition.get(field) if nutrition else None)
        product.recipe_synced_at = now
        product.save(
            update_fields=[
                "ingredients_text",
                "recipe_ingredients_text",
                "allergenen_buiten_tekst",
                "allergens",
                *_NUTRITION_FIELDS,
                "recipe_synced_at",
                "updated_at",
            ],
        )

    return SyncResult(
        synced_count=len(products),
        product_names=[p.name for p in products],
    )


def allergenen_bijwerken(recipe: Recipe, *, actor: Any = None) -> list[str]:
    """Na elke receptopslag (en een allergeen erbij op een ingrediënt): etiket en webshop volgen.

    Voor de producten van *recipe* en van elk recept dat het gebruikt, op elk niveau:

    - Een nieuw allergeen van het recept komt meteen op het product, zonder synchroniseerknop
      (besluit productowner 10 dec 2026, "1a"). Alleen erbij, nooit eraf: een allergeen te veel op het
      etiket is veilig, een te weinig niet. Wat eraf ging en de voeding wachten op "Sync nu"
      (de melding ``recipe_changed`` blijft daarvoor staan).
    - Een declaratie die MadeFlow schreef (``recipe_ingredients_text``), volgt het recept bij
      elke opslag, ook zonder nieuw allergeen: water -> appelsap (besluit productowner 10 dec, "2a").
      Een lege declaratie krijgt de tekst van het recept als er een allergeen bijkomt.
    - Een eigen tekst van de bakker blijft staan. Komt er een allergeen bij, dan onthoudt het
      product dat (``allergenen_buiten_tekst``): de backoffice waarschuwt en de webshop toont de
      allergenen apart onder de tekst (besluit productowner 10 dec, "1a").

    Geeft de namen van de bijgewerkte producten.
    """
    from core.services.activity_log import log_activity
    from products.models import Product
    from recipes.services.recept_subrecept import alle_gebruikers_van

    bijgewerkt: list[str] = []
    for r in [recipe, *alle_gebruikers_van(recipe)]:
        # tenant-unscoped: gescoopt via recipe-FK (recipe is tenant-bound)
        producten = list(Product.objects.filter(recipe=r).order_by("name"))
        if not producten:
            continue
        codes = [a["code"] for a in aggregate_recipe_allergens(r)["allergens"]]
        # Eén keer per recept berekend, en alleen als een product hem nodig heeft.
        tekst_van_recept = cache(partial(_build_ingredients_text, r))
        for product in producten:
            velden, changes = _volg_recept(product, codes, tekst_van_recept)
            if not velden:
                continue
            product.save(update_fields=[*velden, "updated_at"])
            log_activity(
                tenant=r.tenant,
                actor=actor,
                action="product_allergens_auto",
                target_type="product",
                target_id=product.pk,
                target_label=product.name[:200],
                changes={**changes, "recept": r.name},
            )
            bijgewerkt.append(product.name)
    return bijgewerkt


def _volg_recept(
    product: Any, codes: list[str], tekst_van_recept: Callable[[], str]
) -> tuple[list[str], dict[str, Any]]:
    """Zet op *product* wat volgens ``allergenen_bijwerken`` het recept volgt (nog niet bewaard):
    de gewijzigde velden en de wijzigingen voor de audit."""
    oud = list(product.allergens or [])
    erbij = [c for c in codes if c not in oud]
    tekst = (product.ingredients_text or "").strip()
    geschreven = bool(tekst) and _declaratie_volgt(product)
    velden: list[str] = []
    changes: dict[str, Any] = {}
    if erbij:
        product.allergens = sorted({*oud, *erbij})
        velden.append("allergens")
        changes["allergens"] = {"old": oud, "new": product.allergens}
        if tekst and not geschreven:
            product.allergenen_buiten_tekst = sorted(
                {*(product.allergenen_buiten_tekst or []), *erbij}
            )
            velden.append("allergenen_buiten_tekst")
    if geschreven or (erbij and not tekst):
        declaratie = tekst_van_recept()
        if declaratie and declaratie != product.ingredients_text:
            changes["ingredients_text"] = {"old": product.ingredients_text, "new": declaratie}
            product.ingredients_text = declaratie
            product.recipe_ingredients_text = declaratie
            velden += ["ingredients_text", "recipe_ingredients_text"]
    return velden, changes


def declaratie_mist(recipe: Recipe) -> list[dict[str, Any]]:
    """Producten van *recipe* waarvan de eigen declaratietekst een automatisch bijgekomen
    allergeen mogelijk niet noemt (besluit productowner 10 dec 2026, "1a"): per product id, naam en de
    allergeencodes (Nederlands blijft de bron; het scherm vertaalt). Eén query; een allergeen uit een subrecept staat bij het
    recept waar het product aan hangt."""
    from products.models import Product

    # tenant-unscoped: gescoopt via recipe-FK (recipe is tenant-bound)
    kandidaten = (
        Product.objects.filter(recipe=recipe, is_active=True)
        .exclude(allergenen_buiten_tekst__isnull=True)
        .exclude(allergenen_buiten_tekst=[])
        .order_by("name")
    )
    return [
        {"id": p.pk, "naam": p.name, "allergenen": p.declaratie_mist}
        for p in kandidaten
        if p.declaratie_mist
    ]


def echte_achterstand(product: Any) -> bool:
    """Zou "Sync nu" iets op *product* veranderen dat de bakker niet zelf zo wil?

    De tijdregel (``Product.is_recipe_stale``) zegt alleen dat het recept na de laatste sync
    gewijzigd is. Sinds besluit 1a/2a (10 dec 2026) volgen een MadeFlow-tekst en een nieuw
    allergeen het recept al vanzelf; dan stond de balk er voor niets (bakkersproef f87a5ff34,
    oranje 5). Achterstand is: een allergeen dat eraf moet of erbij ontbreekt, een tekst die het
    recept volgt maar afwijkt, of voedingswaarden die afwijken. Een eigen tekst telt niet: die
    blijft staan (1a; een ontbrekend allergeen erin meldt ``declaratie_mist``).
    """
    recipe = product.recipe
    if recipe is None:
        return False
    codes = {a["code"] for a in aggregate_recipe_allergens(recipe)["allergens"]}
    if codes != set(product.allergens or []):
        return True
    if _declaratie_volgt(product) and (product.ingredients_text or "").strip() != (
        _build_ingredients_text(recipe).strip()
    ):
        return True
    voeding = _build_nutrition(recipe) or {}
    return any(_anders(product, veld, voeding.get(veld)) for veld in _NUTRITION_FIELDS)


def _anders(product: Any, veld: str, nieuw: Any) -> bool:
    """Wijkt voedingsveld *veld* van *product* af van *nieuw*, op de decimalen van het veld?"""
    from decimal import Decimal

    oud = getattr(product, veld)
    if oud is None or nieuw is None:
        return (oud is None) != (nieuw is None)
    plaatsen = product._meta.get_field(veld).decimal_places
    stap = Decimal(1).scaleb(-plaatsen)
    return Decimal(str(oud)).quantize(stap) != Decimal(str(nieuw)).quantize(stap)


def _declaratie_volgt(product: Any) -> bool:
    """Volgt de ingrediëntendeclaratie van *product* het recept? Leeg, of precies gelijk aan wat
    MadeFlow er laatst uit het recept schreef (``recipe_ingredients_text``). Niet geraden uit de
    tekst (besluit productowner 10 dec 2026, "2a").

    Tekst die MadeFlow schreef, volgt het recept ook na een ingrediëntwissel (koude blik 4d75c0e1a,
    H1: water -> melk liet "v-water" staan en de webshop toonde geen melk). Tekst die de bakker
    daarna wijzigde, blijft staan (koude blik 69e148947, M1; besluit "1a"). Zonder onthouden tekst
    (van vóór products 0098 en toen niet gelijk aan het recept) weet MadeFlow het niet: de tekst
    blijft staan tot de bakker op "Sync nu" klikt.
    """
    tekst = (product.ingredients_text or "").strip()
    if not tekst:
        return True
    geschreven = product.recipe_ingredients_text
    return geschreven is not None and tekst == geschreven.strip()


def leg_declaratie_vast(product: Any, oude_tekst: str | None = None) -> None:
    """Na opslaan via het productformulier: is de tekst gelijk aan wat het recept nu geeft (de
    synchroniseerknop vulde hem), dan schreef MadeFlow hem en volgt hij het recept. Een andere
    tekst is van de bakker; de bewaarde tekst blijft dan zoals hij was. Paste de bakker de tekst
    aan (*oude_tekst* anders), dan heeft de waarschuwing ``declaratie_mist`` zijn werk gedaan."""
    # audit: geen gebruikersactie - interne bijhouding; de productwijziging zelf logt het PATCH-pad
    if oude_tekst is not None and product.ingredients_text != oude_tekst:
        if product.allergenen_buiten_tekst:
            product.allergenen_buiten_tekst = []
            product.save(update_fields=["allergenen_buiten_tekst"])
    tekst = (product.ingredients_text or "").strip()
    if product.recipe_id is None or not tekst or tekst == (product.recipe_ingredients_text or ""):
        return
    if tekst == _build_ingredients_text(product.recipe).strip():
        product.recipe_ingredients_text = product.ingredients_text
        product.save(update_fields=["recipe_ingredients_text"])


def _uitkomst(recipe: Recipe) -> CalculationResult | None:
    """De doorrekening waar declaratie en voeding per 100 g op rusten (R16a).

    Eén stuk van de batch (R16g: geen poort meer op het stuksgewicht van het recept); lukt dat
    niet, de batch van het recept (``Standaardbatch``): verhoudingen hangen niet aan een stuk.
    None als er niets door te rekenen is (alleen procenten en geen batch, of een kring).
    """
    try:
        return stuks_van_de_batch(recipe, 1)
    except ValueError:
        pass
    try:
        return bereken(recipe, Standaardbatch())
    except (GeenBatch, ValueError, ArithmeticError):
        return None


def _build_ingredients_text(recipe: Recipe) -> str:
    """Build plain-text ingredient declaration (same logic as recipe_search view)."""
    calc_result = _uitkomst(recipe)
    ingredients_text = (
        generate_ingredient_declaration(recipe, calc_result) if calc_result is not None else ""
    )
    if not ingredients_text:
        ingredients_text = generate_ingredient_declaration_from_percentages(recipe)
    return strip_tags(ingredients_text)


def _build_nutrition(recipe: Recipe) -> dict[str, object] | None:
    """Compute Big-7 nutrition per 100g (same logic as calculate endpoint).

    Waarheids-contract: onvolledig = None, nooit een te lage tabel. De engine rekent
    ingredienten zonder voedingswaarden mee als 0 en zet dan `is_complete=False`; die
    uitkomst mag het product niet bereiken, want de webshop toont hem als etiket.
    """
    calc_result = _uitkomst(recipe)
    if calc_result is None:
        return None
    if calc_result.nutrition_per_100g is None:
        return None
    n = calc_result.nutrition_per_100g
    if not n.is_complete:
        return None
    return {
        "energy_kj": n.energy_kj,
        "fat": n.fat,
        "saturated_fat": n.saturated_fat,
        "carbohydrates": n.carbohydrates,
        "sugars": n.sugars,
        "protein": n.protein,
        "salt": n.salt,
    }

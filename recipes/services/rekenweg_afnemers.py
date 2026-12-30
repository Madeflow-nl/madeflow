"""Meten per afnemer en twee metingen vergelijken (plan één rekenweg, R0c).

``vingerafdruk_afnemers`` legt per recept vast wat elke plek die met het recept rekent nu toont,
via zijn bestaande ingang (de service of de helper onder de view, nooit via HTTP). R8a en R8b
zetten die plekken om naar ``bereken``; met ``vergelijk_metingen`` is "voor en na gelijk" dan een
commando in plaats van een oordeel.

Deterministisch: dicts gesorteerd, Decimal als tekst, dataclasses als dict. Een afnemer die een
fout geeft, staat als ``{"fout": ...}`` in de vingerafdruk; de meting loopt door.

Niet per recept gemeten: de massabalans (per periode over alle producten, R8b) en de export
(leest alleen opgeslagen velden, geen som).
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Callable
from decimal import Decimal
from functools import partial
from typing import TYPE_CHECKING, Any

from django.core.exceptions import ValidationError

from recipes.services.rekencontrole import Verschil

if TYPE_CHECKING:
    from recipes.models import Recipe

_GRAM_TOLERANTIE = Decimal("0.01")
_FOUTEN = (ValueError, ValidationError, ArithmeticError, LookupError, TypeError, AttributeError)


def _norm(waarde: Any) -> Any:
    """Maak een uitkomst JSON-vast en vergelijkbaar."""
    if isinstance(waarde, Decimal):
        return str(waarde)
    if dataclasses.is_dataclass(waarde) and not isinstance(waarde, type):
        return _norm(dataclasses.asdict(waarde))
    if isinstance(waarde, dict):
        return {str(k): _norm(v) for k, v in sorted(waarde.items(), key=lambda kv: str(kv[0]))}
    if isinstance(waarde, list | tuple):
        return [_norm(v) for v in waarde]
    return waarde


def _probeer(functie: Callable[[], Any]) -> Any:
    from api.services.agent_lezen_beheer import LeesFout

    try:
        return _norm(functie())
    except (*_FOUTEN, LeesFout) as exc:
        return {"fout": f"{type(exc).__name__}: {exc}"[:300]}


def _receptscherm(recipe: Recipe) -> dict[str, Any]:
    from recipes.services.recipe_detail_context import (
        _batch_calc,
        _cost_summary,
        _hydration_summary,
    )

    calc = _batch_calc(recipe)
    return {
        "kostprijs": _cost_summary(recipe, calc),
        "hydratatie": _hydration_summary(calc),
    }


def _berekening_per_stuk(recipe: Recipe) -> Any:
    from recipes.services.calc.bereken import heeft_batch, stuks_van_de_batch

    if not heeft_batch(recipe):
        return None
    uitkomst = stuks_van_de_batch(recipe, 1)
    return {
        "totaal": uitkomst.total_dough_weight,
        "voeding_100g": uitkomst.nutrition_per_100g,
        "voeding_stuk": uitkomst.nutrition_per_piece,
        "kosten": uitkomst.total_cost,
    }


def _per_product(recipe: Recipe) -> dict[str, Any]:
    from django.utils import timezone

    from products.services.dough_weight import dough_grams_for
    from recipes.services.rekenblad_producten import gekoppelde_producten
    from sourcing.services.trace import _grammen_per_stuk

    # De trace rekent in de receptversie van een bakdag (R16i deel 4a); de meting legt vast wat
    # er vandaag staat.
    vandaag = timezone.localdate()
    uit: dict[str, Any] = {}
    for product in gekoppelde_producten(recipe):
        uit[str(product.pk)] = {
            "deegpot": _probeer(partial(dough_grams_for, product)),
            "trace": _probeer(partial(_grammen_per_stuk, recipe.tenant, product, vandaag)),
        }
    return uit


def vingerafdruk_afnemers(recipe: Recipe) -> dict[str, Any]:
    """Wat elke afnemer nu voor *recipe* toont, genormaliseerd (alleen lezen)."""
    from api.agent_domeinen.recepten import lees
    from recipes.services.recipe_allergens import aggregate_recipe_allergens
    from recipes.services.recipe_calc import nested_compositions_for_display
    from recipes.services.recipe_declarations import (
        generate_ingredient_declaration_from_percentages,
    )
    from recipes.services.sync_products import _build_ingredients_text, _build_nutrition
    from recipes.services.variantgewicht import gewicht_voorstel
    from recipes.views.recipe_read import _hydration_and_declaration

    return {
        "receptscherm": _probeer(lambda: _receptscherm(recipe)),
        "sync_voeding": _probeer(lambda: _build_nutrition(recipe)),
        "sync_declaratie": _probeer(lambda: _build_ingredients_text(recipe)),
        "zoeken_hydratatie_declaratie": _probeer(lambda: _hydration_and_declaration(recipe)),
        "gewicht_voorstel": _probeer(lambda: gewicht_voorstel(recipe)),
        "geneste_weergave": _probeer(lambda: nested_compositions_for_display(recipe)),
        "allergenen": _probeer(lambda: aggregate_recipe_allergens(recipe)),
        "declaratie_procent": _probeer(
            lambda: generate_ingredient_declaration_from_percentages(recipe)
        ),
        "berekening_per_stuk": _probeer(lambda: _berekening_per_stuk(recipe)),
        "agent_lezen": _probeer(lambda: lees(recipe.tenant, {"recept_id": recipe.pk})),
        "per_product": _probeer(lambda: _per_product(recipe)),
    }


# --- vergelijken ----------------------------------------------------------------------------------


def _vergelijk_grammen(naam: str, soort: str, voor: Any, na: Any) -> list[Verschil]:
    voor, na = voor or {}, na or {}
    uit = []
    for sleutel in sorted(set(voor) | set(na)):
        a, b = voor.get(sleutel), na.get(sleutel)
        if a is None or b is None or abs(Decimal(a) - Decimal(b)) > _GRAM_TOLERANTIE:
            uit.append(Verschil(naam, f"{soort} {sleutel}", str(a or "-"), str(b or "-")))
    return uit


def _vergelijk_producten(naam: str, voor: list[Any], na: list[Any]) -> list[Verschil]:
    a = {str(p.get("product")): p for p in voor}
    b = {str(p.get("product")): p for p in na}
    uit = []
    for pid in sorted(set(a) | set(b)):
        pa, pb = a.get(pid, {}), b.get(pid, {})
        for veld in ("werkvel", "fout"):
            if pa.get(veld) != pb.get(veld):
                uit.append(
                    Verschil(naam, f"product {pid} {veld}", str(pa.get(veld)), str(pb.get(veld)))
                )
    return uit


def _vergelijk_afnemers(naam: str, voor: dict[str, Any], na: dict[str, Any]) -> list[Verschil]:
    uit = []
    for afnemer in sorted(set(voor) | set(na)):
        a = json.dumps(voor.get(afnemer), sort_keys=True, ensure_ascii=False)
        b = json.dumps(na.get(afnemer), sort_keys=True, ensure_ascii=False)
        if a != b:
            uit.append(Verschil(naam, f"afnemer {afnemer}", a[:200], b[:200]))
    return uit


def _vergelijk_recept(voor: dict[str, Any], na: dict[str, Any]) -> list[Verschil]:
    naam = f"{na.get('id')} {na.get('naam', voor.get('naam', ''))}"
    uit = []
    if voor.get("fout") != na.get("fout"):
        uit.append(Verschil(naam, "fout", str(voor.get("fout")), str(na.get("fout"))))
    for soort in ("scherm", "standaardbatch"):
        uit.extend(_vergelijk_grammen(naam, soort, voor.get(soort), na.get(soort)))
    uit.extend(_vergelijk_producten(naam, voor.get("producten", []), na.get("producten", [])))
    if "afnemers" in voor and "afnemers" in na:
        uit.extend(_vergelijk_afnemers(naam, voor["afnemers"], na["afnemers"]))
    return uit


def vergelijk_metingen(voor: dict[str, Any], na: dict[str, Any]) -> list[Verschil]:
    """Alle verschillen tussen twee metingen van ``recept_rekenweg meet``.

    Grammen op 0,01 g, al het andere exact. Een recept dat in één van beide ontbreekt, is een
    verschil (geen stille drop). Metingen van twee bakkerijen: ``ValidationError``.
    """
    if voor.get("tenant") != na.get("tenant"):
        raise ValidationError("De metingen zijn van verschillende bakkerijen.")
    a = {r["id"]: r for r in voor["recepten"]}
    b = {r["id"]: r for r in na["recepten"]}
    uit: list[Verschil] = []
    for rid in sorted(set(a) | set(b)):
        if rid not in a or rid not in b:
            naam = f"{rid} {(a.get(rid) or b.get(rid) or {}).get('naam', '')}"
            uit.append(
                Verschil(
                    naam, "recept", "aanwezig" if rid in a else "-", "aanwezig" if rid in b else "-"
                )
            )
            continue
        uit.extend(_vergelijk_recept(a[rid], b[rid]))
    return uit

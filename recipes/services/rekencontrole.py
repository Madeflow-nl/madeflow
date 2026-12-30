"""Rekencontrole: alle recepten van een bakkerij doorrekenen en metingen vergelijken.

Vangnet van PLAN_RECEPT_VERSIES (fase A): vóór en na een rekenwijziging de
uitkomst van elk actief recept vastleggen, zodat bewezen is dat per-stuk-recepten
exact gelijk blijven en alleen de bedoelde recepten veranderen.

Waarheids-contract:
- Doorrekenen gaat langs dezelfde route als productie: ``build_payload_from_recipe``
  + ``compute_full_result``, met het opgeslagen aantal (``default_quantity``), één stuk van de
  batch (``bereken.stuk_van_de_standaardbatch``: ``batch_g`` / verlies / aantal, R16g; niet het
  stuksgewicht van het recept) en het verlies uit ``resolve_recipe_loss``.
- Alleen lezen. Een recept dat niet door te rekenen is, wordt vastgelegd met
  ``fout`` in plaats van overgeslagen: een verdwenen recept is ook een verschil.
- Getallen staan als tekst in de meting (Decimal exact, JSON-veilig).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.core.exceptions import ValidationError

from recipes.models import Recipe
from recipes.services.calc.integrations import compute_full_result
from recipes.services.calc.payload_io import build_payload_from_recipe
from recipes.services.getal_tonen import gram_tonen
from recipes.services.recipe_calc import resolve_recipe_loss

if TYPE_CHECKING:
    from core.models import Tenant
    from recipes.services.calc.stand import Stand

_VASTE_VELDEN = (
    "naam",
    "batch_invoer",
    "aantal",
    "batch",
    "verlies",
    "totaal_deeg",
    "allergenen",
    "declaratie",
    "fout",
)


@dataclass(frozen=True)
class Verschil:
    """Eén afwijking tussen twee metingen van hetzelfde recept."""

    recept: str
    veld: str
    oud: str
    nieuw: str


def meet_recepten(tenant: Tenant) -> dict[str, Any]:
    """Reken elk actief recept van *tenant* door en geef de meting terug.

    Vorm: ``{"tenant": slug, "recepten": {"<pk>": {...}}}``. Per recept: naam,
    batch_invoer, aantal, batch, verlies, totaal_deeg, grammen per
    ``<parent>/<onderdeel>/<ingrediënt>``, allergenen, declaratie, of ``fout``.
    """
    recepten = (
        Recipe.objects.for_tenant(tenant)
        .filter(is_active=True)
        .select_related("tenant")
        .order_by("pk")
    )
    return {
        "tenant": tenant.slug,
        "recepten": {str(recipe.pk): _meet_recept(recipe) for recipe in recepten},
    }


# Rekengewicht voor een recept zonder batch (vooral subrecepten): allergenen, declaratie en
# de verhouding van de grammen hangen er niet van af, dus die zijn dan toch te vergelijken.
_MEETGEWICHT = Decimal("1000")


def _meet_recept(
    recipe: Recipe,
    *,
    zonder_batch: bool = False,
    standen: Mapping[int, Stand] | None = None,
) -> dict[str, Any]:
    """Meet de rekenuitkomst van *recipe*.

    ``zonder_batch``: reken een recept zonder batch door op ``_MEETGEWICHT`` per stuk in
    plaats van te stoppen (receptversies: allergeenmelding en rondgang). Standaard uit, zodat
    eerder opgeslagen metingen vergelijkbaar blijven.

    ``standen`` (R14c): meet op standen in het geheugen (``calc/stand.py``), zoals ``bereken``;
    een stand van een andere bakkerij is een ``ValidationError``.
    """
    from recipes.services.calc.bereken import standaardbatch_g, stuk_van_de_standaardbatch

    bron = None
    if standen:
        from recipes.services.calc.stand import Bron

        bron = Bron.uit(recipe.tenant_id, standen)
        recipe = bron.recept(recipe, None)
    batch = standaardbatch_g(recipe, bron)
    meting: dict[str, Any] = {
        "naam": recipe.name,
        "batch_invoer": recipe.batch_invoer,
        "aantal": recipe.default_quantity,
        # Op 0,01 g zoals het scherm (batch_g bewaard op 0,0001 g; de productowner 9 dec "1a").
        "batch": str(gram_tonen(batch)) if batch is not None else None,
    }
    gewicht = stuk_van_de_standaardbatch(recipe, bron) if batch is not None else None
    gewicht = gewicht or (_MEETGEWICHT if zonder_batch else None)
    if not gewicht:
        meting["fout"] = "geen batch"
        return meting

    productieverlies, bakverlies = resolve_recipe_loss(recipe)
    meting["verlies"] = [str(productieverlies), str(bakverlies)]
    try:
        payload = build_payload_from_recipe(
            recipe,
            recipe.default_quantity or 1,
            gewicht,
            productieverlies,
            bakverlies,
            standen=bron,
        )
        uitkomst = compute_full_result(payload)
    except (ValueError, ValidationError, ArithmeticError) as exc:
        meting["fout"] = str(exc)
        return meting

    meting["totaal_deeg"] = str(uitkomst.total_dough_weight)
    meting["grammen"] = {
        f"{comp.parent_recipe_id}/{comp.recipe_id}/{ing.ingredient_id}": str(ing.grams)
        for comp in uitkomst.components
        for ing in comp.ingredients
    }
    meting["allergenen"] = sorted(entry.code for entry in uitkomst.allergens.allergens)
    meting["declaratie"] = uitkomst.ingredient_declaration.html
    return meting


def vergelijk_metingen(oud: dict[str, Any], nieuw: dict[str, Any]) -> list[Verschil]:
    """Geef alle verschillen tussen twee metingen van dezelfde bakkerij.

    Fail-closed: metingen van twee verschillende bakkerijen vergelijken is
    zinloos en geeft ``ValidationError`` in plaats van een lange, misleidende lijst.
    """
    if oud.get("tenant") != nieuw.get("tenant"):
        raise ValidationError("De metingen zijn van verschillende bakkerijen.")

    verschillen: list[Verschil] = []
    oude_recepten: dict[str, Any] = oud["recepten"]
    nieuwe_recepten: dict[str, Any] = nieuw["recepten"]
    for pk in sorted(set(oude_recepten) | set(nieuwe_recepten), key=int):
        voor = oude_recepten.get(pk)
        na = nieuwe_recepten.get(pk)
        if voor is None or na is None:
            naam = (voor or na or {}).get("naam", pk)
            verschillen.append(
                Verschil(naam, "recept", "aanwezig" if voor else "-", "aanwezig" if na else "-")
            )
            continue
        verschillen.extend(_vergelijk_recept(voor, na))
    return verschillen


def _vergelijk_recept(voor: dict[str, Any], na: dict[str, Any]) -> list[Verschil]:
    naam = str(na.get("naam", voor.get("naam", "")))
    verschillen = [
        Verschil(naam, veld, str(voor.get(veld)), str(na.get(veld)))
        for veld in _VASTE_VELDEN
        if voor.get(veld) != na.get(veld)
    ]
    grammen_voor: dict[str, str] = voor.get("grammen", {})
    grammen_na: dict[str, str] = na.get("grammen", {})
    verschillen.extend(
        Verschil(
            naam, f"gram {sleutel}", grammen_voor.get(sleutel, "-"), grammen_na.get(sleutel, "-")
        )
        for sleutel in sorted(set(grammen_voor) | set(grammen_na))
        if grammen_voor.get(sleutel) != grammen_na.get(sleutel)
    )
    return verschillen

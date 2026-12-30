"""Leestools voor de inkoopsleutel (ADR-0019 Regel 8, scope ``inkoop.lezen``).

Output is een expliciete allowlist: geen bestand, geen URL naar het bestand, geen prijzen
(prijsakkoord valt buiten de agent). ``ruwe_naam`` en de leveranciersnaam komen van de bon zelf:
tekst van buiten, die de AI-assistent als onbetrouwbaar moet behandelen (V-I5). Vast aantal
queries, los van het aantal resultaten.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.db.models import Count

from recipes.models import Ingredient
from sourcing.models import Levering, Leveringsregel

if TYPE_CHECKING:
    from core.models import Tenant

MAX_RESULTATEN = 50


def _getal(waarde: Decimal | None) -> str | None:
    return None if waarde is None else str(waarde)


def _kop(levering: Levering) -> dict[str, Any]:
    return {
        "id": levering.pk,
        "leveringsdatum": levering.leveringsdatum.isoformat(),
        "leverancier": levering.supplier.name if levering.supplier else None,
        "status": levering.status,
        "bron": levering.bron,
        "controle_status": levering.controle_status,
        "totaalbedrag": _getal(levering.totaalbedrag),
    }


def zoek_leveringen(
    tenant: Tenant,
    *,
    leverancier: str = "",
    van: date | None = None,
    tot: date | None = None,
    status: str = "",
) -> list[dict[str, Any]]:
    """Hooguit 50 leveringen van ``tenant``, nieuwste eerst; om dubbelen te weren vóór upload."""
    qs = Levering.objects.for_tenant(tenant).select_related("supplier")
    if leverancier:
        qs = qs.filter(supplier__name__icontains=leverancier)
    if van is not None:
        qs = qs.filter(leveringsdatum__gte=van)
    if tot is not None:
        qs = qs.filter(leveringsdatum__lte=tot)
    if status:
        qs = qs.filter(status=status)
    qs = qs.annotate(aantal=Count("regels")).order_by("-leveringsdatum", "-pk")
    return [{**_kop(lev), "aantal_regels": lev.aantal} for lev in qs[:MAX_RESULTATEN]]


def _regel(regel: Leveringsregel) -> dict[str, Any]:
    return {
        "id": regel.pk,
        "ruwe_naam": regel.ruwe_naam,
        "hoeveelheid": _getal(regel.hoeveelheid),
        "eenheid": regel.eenheid,
        "stuks_per_colli": _getal(regel.stuks_per_colli),
        "inhoud_per_stuk": _getal(regel.inhoud_per_stuk),
        "inhoud_eenheid": regel.inhoud_eenheid,
        "netto_gewicht_g": _getal(regel.netto_gewicht_g),
        "ingredient_id": regel.ingredient_id,
        "ingredient": regel.ingredient.name if regel.ingredient else None,
        "is_organic": regel.is_organic,
        "regel_soort": regel.regel_soort,
        "controle_status": regel.controle_status,
    }


def lees_levering(tenant: Tenant, levering_id: int) -> dict[str, Any] | None:
    """Eén levering met regels, of ``None`` als hij niet bij ``tenant`` hoort."""
    levering = (
        Levering.objects.for_tenant(tenant)
        .select_related("supplier")
        .filter(pk=levering_id)
        .first()
    )
    if levering is None:
        return None
    regels = Leveringsregel.objects.filter(levering=levering).select_related("ingredient")
    return {
        **_kop(levering),
        "heeft_bestand": bool(levering.foto),
        "leesfout": levering.leesfout,
        "regels": [_regel(r) for r in regels],
    }


def zoek_ingredienten(tenant: Tenant, tekst: str) -> list[dict[str, Any]]:
    """Hooguit 50 actieve ingrediënten van ``tenant`` op naam."""
    qs = Ingredient.objects.filter(tenant=tenant, is_active=True, name__icontains=tekst)
    return [
        {"id": i.pk, "naam": i.name, "is_organic": i.is_organic}
        for i in qs.order_by("name")[:MAX_RESULTATEN]
    ]

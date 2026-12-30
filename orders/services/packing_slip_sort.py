"""Pakbon-sortering: pure functies + label voor footer.

Gestuurd vanuit BrandKit-instellingen (`get_packbon_sort_settings(tenant)`
in `branding/services_packbon.py`). Geen Django ORM in deze laag - werkt
op meegegeven OrderLine-instances + hun `product`. Caller is
verantwoordelijk voor `select_related("product")`.

Fail-closed: onbekende strategy of direction -> `ValueError`. Caller
moet alleen gevalideerde waarden uit BrandKit doorgeven (Form-buitendeur
in `production/forms.py`). Voor de PDF-flow kapselt
`orders/services/pakbon_batch.py:apply_sort_settings` deze ValueError in
met een fallback naar sku/asc + warning-log (ADR-0002 regel 2).

Groepering op productcategorie is bewust geen onderdeel van deze module
(zie tripwire 2026-05-09 in PLAN_PAKBON_SORTERING.md).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from orders.models import OrderLine


VALID_STRATEGIES = frozenset({"sku", "name", "qty"})
VALID_DIRECTIONS = frozenset({"asc", "desc"})

_NATURAL_SPLIT = re.compile(r"(\d+)")

_SORT_LABELS: dict[tuple[str, str], str] = {
    ("sku", "asc"): "Gesorteerd op: SKU oplopend",
    ("sku", "desc"): "Gesorteerd op: SKU aflopend",
    ("name", "asc"): "Gesorteerd op: Naam oplopend",
    ("name", "desc"): "Gesorteerd op: Naam aflopend",
    ("qty", "asc"): "Gesorteerd op: Aantal oplopend",
    ("qty", "desc"): "Gesorteerd op: Aantal aflopend",
}


def _natural_key(value: str) -> tuple[Any, ...]:
    """Split string in numerieke + alfabetische segmenten voor natural sort.

    "100" en "20" worden vergeleken als ints zodat 20 < 100 (niet "100" < "20").
    Alfabetische segmenten gaan via casefold (case-insensitive).
    """
    parts = _NATURAL_SPLIT.split(value)
    return tuple(int(p) if p.isdigit() else p.casefold() for p in parts)


def _sku_key(line: OrderLine) -> tuple[int, tuple[Any, ...]]:
    """Sort-key voor SKU. None/leeg -> achteraan via missing-flag."""
    product = getattr(line, "product", None)
    raw_sku = getattr(product, "sku", None) or ""
    normalized = raw_sku.strip()
    if not normalized:
        return (1, ())  # missing -> achteraan, stabiele relatieve volgorde
    return (0, _natural_key(normalized))


def _name_key(line: OrderLine) -> tuple[int, str]:
    """Sort-key voor productnaam. Leeg -> achteraan."""
    product = getattr(line, "product", None)
    raw_name = getattr(product, "name", None) or ""
    normalized = raw_name.strip()
    if not normalized:
        return (1, "")
    return (0, normalized.casefold())


def _qty_key(line: OrderLine) -> int:
    """Sort-key voor aantal. None -> 0."""
    return line.quantity or 0


_KEY_BY_STRATEGY: dict[str, Callable[[Any], Any]] = {
    "sku": _sku_key,
    "name": _name_key,
    "qty": _qty_key,
}


def sort_packing_slip_lines(
    lines: list[OrderLine], strategy: str, direction: str
) -> list[OrderLine]:
    """Sorteer pakbon-regels volgens strategy + direction.

    Args:
        lines: lijst OrderLine-instances. Niet gemuteerd; nieuwe lijst terug.
        strategy: "sku", "name" of "qty".
        direction: "asc" of "desc".

    Returns:
        Nieuwe gesorteerde lijst.

    Raises:
        ValueError: bij onbekende strategy of direction.
    """
    if strategy not in VALID_STRATEGIES:
        raise ValueError(
            f"Unknown sort strategy {strategy!r}; expected one of {sorted(VALID_STRATEGIES)}"
        )
    if direction not in VALID_DIRECTIONS:
        raise ValueError(
            f"Unknown sort direction {direction!r}; expected one of {sorted(VALID_DIRECTIONS)}"
        )

    key_fn = _KEY_BY_STRATEGY[strategy]
    return sorted(lines, key=key_fn, reverse=(direction == "desc"))


def get_sort_label(strategy: str, direction: str) -> str:
    """NL label voor footer ("Gesorteerd op: SKU oplopend" etc.).

    Raises:
        ValueError: bij onbekende combinatie.
    """
    try:
        return _SORT_LABELS[(strategy, direction)]
    except KeyError as exc:
        raise ValueError(f"Unknown sort label combination ({strategy!r}, {direction!r})") from exc

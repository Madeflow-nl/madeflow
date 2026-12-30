"""Welk pakket hoort bij deze koppeling (ADR-0022).

Alleen pakketten die de afspraak invullen staan hier. Moneybird loopt nog via zijn eigen
takken in de gedeelde laag; ``uses_contract`` zegt welke weg geldt.

Kastellingen hebben een eigen, smallere ingang (PLAN_MONEYBIRD_KASTELLINGEN, keuze 1a): een pakket
buiten de afspraak kan wel tellingen boeken, zonder dat facturen, betalingen of de dagomzet van weg
veranderen.
"""

from __future__ import annotations

from typing import Any

from core.exceptions import AccountingSyncError
from orders.services.providers.contract import AccountingProvider
from orders.services.providers.exact_provider import ExactProvider
from orders.services.providers.moneybird_kastelling import MoneybirdCashCounts
from orders.services.providers.snelstart_provider import SnelStartProvider

_PROVIDERS: dict[str, AccountingProvider] = {
    "exact": ExactProvider(),
    "snelstart": SnelStartProvider(),
}


# Pakketten buiten de afspraak die wel tellingen boeken (de vier functies van
# ``accounting_delivery_kastelling.books_cash_counts``).
_CASH_COUNTS: dict[str, Any] = {"moneybird": MoneybirdCashCounts()}


def uses_contract(provider_name: str) -> bool:
    return provider_name in _PROVIDERS


def provider_for(config: Any) -> AccountingProvider:
    """Het pakket van deze koppeling. Onbekende naam: fail-closed, er wordt niets geboekt."""
    name = str(getattr(config, "provider", ""))
    try:
        return _PROVIDERS[name]
    except KeyError:
        raise AccountingSyncError(f"Boekhoudpakket '{name}' is niet bekend") from None


def cash_count_provider_for(config: Any) -> Any:
    """Wie de tellingen van deze koppeling boekt. Onbekend: fail-closed, zoals ``provider_for``."""
    name = str(getattr(config, "provider", ""))
    if name in _CASH_COUNTS:
        return _CASH_COUNTS[name]
    return provider_for(config)

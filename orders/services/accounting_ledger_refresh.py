"""Ververs de grootboek-keuzelijst (cache) zonder de mapping te raken.

De keuzelijst in de mapping-editor is een snapshot dat bij het koppelen is
opgehaald. Rekeningen die de bakker daarna in zijn pakket aanmaakt (bv. een
Mollie-tussenrekening voor systeemsleutel 1300) staan nog niet in die cache.
Deze service haalt de lijst opnieuw op en overschrijft uitsluitend de cache.

HARD: nooit ``ledger_accounts_mapping`` aanraken en nooit auto-match draaien -
dat zou de zelf-ingestelde 1300/1600/kas + categorie-koppelingen wissen.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from core.exceptions import AccountingSyncError
from orders.services.accounting_snelstart_setup import (
    fetch_ledger_accounts as fetch_snelstart_ledger_accounts,
)
from orders.services.providers.exact import (
    fetch_ledger_accounts as fetch_exact_ledger_accounts,
)
from orders.services.providers.moneybird import (
    fetch_ledger_accounts as fetch_moneybird_ledger_accounts,
)

if TYPE_CHECKING:
    from orders.models import AccountingConfig

# Per provider: de fetch-functie (uit COMMIT_1) + de cache-key die hij schrijft.
# Moneybird/Exact cachen onder "ledger_accounts", SnelStart onder
# "ledger_accounts_cache" (zie accounting_ledger_options._PROVIDER_LEDGER_FIELDS).
# Eén bron voor de dispatch; de view dispatcht niet zelf.
_PROVIDER_FETCH: dict[str, tuple[Callable[[Any], list[Any]], str]] = {
    "moneybird": (fetch_moneybird_ledger_accounts, "ledger_accounts"),
    "exact": (fetch_exact_ledger_accounts, "ledger_accounts"),
    "snelstart": (fetch_snelstart_ledger_accounts, "ledger_accounts_cache"),
}


def refresh_ledger_accounts(config: AccountingConfig) -> int:
    """Haal de grootboeklijst opnieuw op, cache hem, en geef het aantal terug.

    Roept de provider-eigen ``fetch_ledger_accounts`` aan (die de cache-key in
    ``config.credentials`` schrijft) en saved daarna. Cleart ``last_error`` bij
    succes. Raakt ``ledger_accounts_mapping`` NOOIT aan en draait NOOIT auto-match.

    Empty-guard (fail-closed): geeft de provider een lege lijst terug, dan zou de
    fetch de cache met ``[]`` overschrijven. We herstellen dan de bestaande cache
    en raisen, zodat een hapering de dropdown niet leegt. Een mislukte fetch (token
    verlopen, non-200) raised al uit de fetch zelf, vóór de cache geschreven is.
    """
    dispatch = _PROVIDER_FETCH.get(config.provider)
    if dispatch is None:
        raise AccountingSyncError(f"Verversen niet ondersteund voor {config.provider}")
    fetch, cache_key = dispatch

    creds = config.credentials or {}
    previous = creds.get(cache_key)  # snapshot vóór de fetch (empty-guard)

    accounts = fetch(config)  # schrijft config.credentials[cache_key] in-place

    if not accounts:
        # Fail-closed: een lege respons mag de bestaande cache niet wissen.
        if previous is None:
            config.credentials.pop(cache_key, None)
        else:
            config.credentials[cache_key] = previous
        raise AccountingSyncError(
            "Geen grootboeken ontvangen van je boekhoudpakket; de lijst is niet vernieuwd."
        )

    config.last_error = ""
    config.save(update_fields=["credentials", "last_error", "updated_at"])
    return len(accounts)

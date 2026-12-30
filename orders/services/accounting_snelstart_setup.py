"""SnelStart metadata-fetch bij koppelen.

Eenmalig (bij connect) haalt MadeFlow de administratie (via ``/companyInfo``), BTW-tarieven en
grootboeken op uit SnelStart. De connect-view cached die lijsten als plain
dict-keys in ``AccountingConfig.credentials`` (geen secrets). Daarna leest de
sync-laag uit die cache (zie ``snelstart._map_vat_code``) i.p.v. een hardcoded map.

Equivalent van wat de OAuth-callback voor Moneybird doet, maar SnelStart koppelt
via maatwerksleutel i.p.v. OAuth.
"""

from __future__ import annotations

from typing import Any

from core.exceptions import AccountingSyncError
from orders.services.providers.snelstart import (
    SNELSTART_API_BASE,
    _get_headers,
    _request_with_retry,
)


def _fetch_list(config: Any, headers: dict[str, str], endpoint: str) -> list[dict[str, Any]]:
    """GET één SnelStart-collectie. Fail-closed: non-200 -> AccountingSyncError."""
    resp = _request_with_retry(
        "GET", f"{SNELSTART_API_BASE}/{endpoint}", headers, config, timeout=30
    )
    if resp.status_code != 200:
        raise AccountingSyncError(
            f"SnelStart {endpoint} ophalen mislukt: {resp.status_code} {resp.text[:200]}",
            status_code=resp.status_code,
        )
    data = resp.json()
    return data if isinstance(data, list) else []


def _fetch_administration(config: Any, headers: dict[str, str]) -> list[dict[str, Any]]:
    """De administratie van deze koppelsleutel, als lijst van één.

    Een koppelsleutel hoort bij precies één administratie; SnelStart kent geen lijst van
    administraties. ``/companyInfo`` geeft haar id en naam. Fail-closed zoals ``_fetch_list``.
    """
    resp = _request_with_retry(
        "GET", f"{SNELSTART_API_BASE}/companyInfo", headers, config, timeout=30
    )
    if resp.status_code != 200:
        raise AccountingSyncError(
            f"SnelStart companyInfo ophalen mislukt: {resp.status_code} {resp.text[:200]}",
            status_code=resp.status_code,
        )
    data = resp.json()
    admin_id = (
        str((data or {}).get("administratieIdentifier") or "") if isinstance(data, dict) else ""
    )
    if not admin_id:
        raise AccountingSyncError("SnelStart gaf geen administratie terug bij deze sleutel")
    return [{"id": admin_id, "naam": str(data.get("administratieNaam") or "")}]


def fetch_metadata(config: Any) -> dict[str, Any]:
    """Haal administraties + BTW-tarieven + grootboeken + dagboeken op uit SnelStart.

    Returnt ``{"administrations": [...], "tax_rates": [...], "ledger_accounts": [...],
    "journals": [...]}``. De dagboeken vullen bij het koppelen meteen de keuzelijsten van de
    inrichting (rondgang 1 dec 2026: na opnieuw koppelen waren die leeg).
    Fail-closed: faalt één van de drie GETs, dan raised de helper en wordt er
    niets teruggegeven (de caller schrijft dus nooit een halve cache). Gebruikt
    ``_request_with_retry`` (token-refresh + 401-retry uit COMMIT_2).
    """
    headers = _get_headers(config)
    return {
        "administrations": _fetch_administration(config, headers),
        "tax_rates": _fetch_list(config, headers, "btwtarieven"),
        "ledger_accounts": _fetch_list(config, headers, "grootboeken"),
        "journals": _fetch_list(config, headers, "dagboeken"),
    }


def fetch_ledger_accounts(config: Any) -> list[dict[str, Any]]:
    """Haal alleen de grootboeken op uit SnelStart en cache ze in ``credentials``.

    Schrijft de rauwe ``/grootboeken``-lijst naar
    ``config.credentials["ledger_accounts_cache"]`` (de SnelStart-cache-key, anders
    dan Moneybird/Exact) en retourneert die. Raakt ``ledger_accounts_mapping`` NIET
    aan en doet GEEN ``config.save()`` (de caller saved). Fail-closed: een mislukte
    GET raised ``AccountingSyncError`` via ``_fetch_list`` zodat er nooit een halve
    cache geschreven wordt.

    Per-provider tegenhanger van ``moneybird.fetch_ledger_accounts`` /
    ``exact.fetch_ledger_accounts``; de SnelStart-connect blijft ``fetch_metadata``
    gebruiken (haalt ook administraties + btw op).
    """
    headers = _get_headers(config)
    accounts = _fetch_list(config, headers, "grootboeken")
    creds = config.credentials or {}
    creds["ledger_accounts_cache"] = accounts
    config.credentials = creds
    return accounts

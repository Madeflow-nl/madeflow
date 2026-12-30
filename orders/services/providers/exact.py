"""Exact Online provider — rekeningen ophalen en de verbinding testen.

De dagomzet staat in exact_daily_revenue.py, facturen in exact_invoices.py.

API docs: https://start.exactonline.nl/docs/HlpRestAPIResources.aspx
Base URL: https://start.exactonline.nl/api/v1/{division}/
Aanroepen lopen via exact_client (limieten, foutvormen, paginering).
"""

from __future__ import annotations

import logging
from typing import Any

from core.exceptions import AccountingSyncError
from orders.services.providers.exact_client import EXACT_API_BASE
from orders.services.providers.exact_client import api_url as _api_url
from orders.services.providers.exact_client import get_headers as _get_headers
from orders.services.providers.exact_client import raw_request as _request_with_retry

logger = logging.getLogger(__name__)

EXACT_AUTH_URL = "https://start.exactonline.nl/api/oauth2/auth"
EXACT_TOKEN_URL = "https://start.exactonline.nl/api/oauth2/token"


def fetch_ledger_accounts(config: Any) -> list[dict[str, Any]]:
    """Haal de grootboekrekeningen (GLAccounts) op uit Exact en cache ze.

    Schrijft de genormaliseerde lijst (``{id, code, name}``) naar
    ``config.credentials["ledger_accounts"]`` en retourneert die. Raakt
    ``ledger_accounts_mapping`` NIET aan en doet GEEN ``config.save()`` (de caller
    saved). Fail-closed: een mislukte token-refresh of een non-200-respons raised
    ``AccountingSyncError`` zodat er nooit een halve cache geschreven wordt.

    GEEN empty-guard: een lege provider-respons overschrijft de cache met ``[]``,
    byte-voor-byte gelijk aan de huidige OAuth-connect-fetch. De guard die een
    hapering niet de dropdown laat wissen zit in de refresh-service (COMMIT_2).
    """
    headers = _get_headers(config)
    resp = _request_with_retry(
        "GET", _api_url(config, "financial/GLAccounts?$select=ID,Code,Description,Type"), headers
    )
    if resp.status_code != 200:
        raise AccountingSyncError(
            f"Exact Online grootboeken ophalen mislukt: {resp.status_code} {resp.text[:200]}"
        )
    accounts = [
        {
            "id": str(gl["ID"]),
            "code": str(gl.get("Code", "")),
            "name": gl.get("Description", ""),
            "type": int(gl.get("Type") or 0),
        }
        for gl in resp.json().get("d", {}).get("results", [])
    ]
    creds = config.credentials or {}
    creds["ledger_accounts"] = accounts
    config.credentials = creds
    return accounts


def test_connection(config: Any) -> bool:
    """Test of Exact Online credentials geldig zijn via /current/Me endpoint."""
    try:
        headers = _get_headers(config)
        resp = _request_with_retry(
            "GET", f"{EXACT_API_BASE}/current/Me?$select=CurrentDivision", headers
        )
        return resp.status_code == 200
    except (AccountingSyncError, Exception):
        return False

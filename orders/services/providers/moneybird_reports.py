"""Read-only Moneybird-rapporten voor de eindtoets (ADR-0014, COMMIT_11).

Vorm volgens de spike van 27 sep 2026: ``reports/tax.json?period=YYYYMM`` (alleen per
maand) geeft per btw-tarief ``percentage``, ``type`` en ``tax``; ``reports/profit_loss.json``
geeft ``revenue_by_ledger_account.ledger_accounts`` met ``ledger_account_id`` en ``value``.
Fail-closed: een non-200 of een onverwachte vorm raised ``AccountingSyncError`` (de caller
markeert de periode als niet gecontroleerd; nooit een vals "ok").
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from core.exceptions import AccountingSyncError
from orders.services.providers.moneybird import _api_url, _get_headers, _request_with_retry


def _get_report(config: Any, path: str) -> dict[str, Any]:
    resp = _request_with_retry("GET", _api_url(config, path), _get_headers(config))
    if resp.status_code != 200:
        raise AccountingSyncError(
            f"Moneybird-rapport ophalen mislukt: {resp.status_code} {resp.text[:200]}"
        )
    body = resp.json()
    if not isinstance(body, dict):
        raise AccountingSyncError("Moneybird-rapport: onverwachte respons-vorm")
    return body


def fetch_sales_tax_by_rate(config: Any, period: str) -> dict[Decimal, Decimal]:
    """Verkoop-btw per tarief (als breuk, 0.09) uit het btw-rapport van één maand ``YYYYMM``."""
    body = _get_report(config, f"reports/tax.json?period={period}")
    rates = body.get("tax_rates")
    if not isinstance(rates, list):
        raise AccountingSyncError("Moneybird btw-rapport: tax_rates ontbreekt")
    out: dict[Decimal, Decimal] = {}
    try:
        for row in rates:
            if not isinstance(row, dict) or row.get("type") != "sales_invoice":
                continue
            rate = Decimal(str(row["percentage"])) / 100
            out[rate] = out.get(rate, Decimal("0")) + Decimal(str(row.get("tax") or "0"))
    except (KeyError, InvalidOperation) as exc:
        raise AccountingSyncError(f"Moneybird btw-rapport onleesbaar: {exc}") from exc
    return out


def fetch_revenue_by_ledger(config: Any, period: str) -> dict[str, Decimal]:
    """Omzet per grootboekrekening (provider-id) uit de winst-en-verliesrekening van ``period``."""
    body = _get_report(config, f"reports/profit_loss.json?period={period}")
    revenue = body.get("revenue_by_ledger_account")
    accounts = revenue.get("ledger_accounts") if isinstance(revenue, dict) else None
    if not isinstance(accounts, list):
        raise AccountingSyncError("Moneybird W&V-rapport: omzet per grootboek ontbreekt")
    try:
        return {
            str(a["ledger_account_id"]): Decimal(str(a.get("value") or "0"))
            for a in accounts
            if isinstance(a, dict)
        }
    except (KeyError, InvalidOperation) as exc:
        raise AccountingSyncError(f"Moneybird W&V-rapport onleesbaar: {exc}") from exc

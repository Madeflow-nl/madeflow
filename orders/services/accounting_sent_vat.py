"""Momentopname van de verstuurde btw per tarief (koude blik 27 sep 2026, ADR-0014).

Moneybird rondt btw per detailregel af, dus de btw van een document hangt af van hoe de
regels bij het versturen gegroepeerd waren. Die groepering volgt de koppeling op dat
moment. Verandert de koppeling later (omzet per tarief aan of uit, categorieën hermapt), dan
zou een herberekening iets anders verwachten dan er echt verstuurd is. Daarom legt de push
direct na succes vast wat er per tarief verstuurd is; de eindtoets gebruikt die opname.

Contract: ``{tarief-als-breuk: btw}`` met str-waarden, zoals Moneybird rekent
(``vat_from_incl`` per regel). Read-only richting Moneybird; schrijft alleen het veld.
"""

from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any

from orders.services.providers.moneybird import invoice_entries, ledger_lines
from orders.services.providers.moneybird_daily_revenue import daily_revenue_entries
from pricing.vat import vat_from_incl

logger = logging.getLogger(__name__)


def _by_rate(lines: list[tuple[Decimal, Decimal]]) -> dict[str, str]:
    totals: dict[Decimal, Decimal] = {}
    for rate, incl in lines:
        totals[rate] = totals.get(rate, Decimal("0")) + vat_from_incl(incl, rate)
    return {f"{rate.normalize():f}": str(vat) for rate, vat in totals.items()}


def daily_revenue_sent_vat(config: Any, export: dict[str, Any]) -> dict[str, str]:
    """Btw per tarief van een externe dagomzet-factuur, gegroepeerd zoals nu verstuurd."""
    mapping = (config.credentials or {}).get("ledger_accounts_mapping") or {}
    lines = ledger_lines(mapping, daily_revenue_entries(export), export.get("vat_breakdown", []))
    return _by_rate([(line.rate, line.incl) for line in lines])


def invoice_sent_vat(config: Any, export: dict[str, Any]) -> dict[str, str]:
    """Btw per tarief van een factuur of creditnota, gegroepeerd zoals nu verstuurd."""
    mapping = (config.credentials or {}).get("ledger_accounts_mapping") or {}
    if mapping:
        lines = ledger_lines(mapping, invoice_entries(export), export.get("vat_breakdown", []))
        return _by_rate([(line.rate, line.incl) for line in lines])
    pairs: list[tuple[Decimal, Decimal]] = []
    for vat in export.get("vat_breakdown", []):
        rate = Decimal(str(vat["rate"]))
        rate = rate / 100 if rate >= 1 else rate
        pairs.append((rate, Decimal(str(vat["base"])) + Decimal(str(vat["amount"]))))
    return _by_rate(pairs)


def record_sent_vat(obj: Any, snapshot_fn: Any, config: Any, export: dict[str, Any]) -> None:
    """Leg de momentopname vast op ``obj`` (DailyRevenue of Invoice), direct na de push.

    Mag de geslaagde sync nooit breken: bij een fout blijft het veld leeg en valt de
    eindtoets terug op herberekenen (en logt dit).
    """
    # audit: geen gebruikersactie - boekhoudsync legt vast wat verstuurd is
    try:
        obj.accounting_sent_vat = snapshot_fn(config, export)
        obj.save(update_fields=["accounting_sent_vat", "updated_at"])
    except Exception:  # noqa: BLE001
        logger.exception("accounting_sent_vat_snapshot_failed")

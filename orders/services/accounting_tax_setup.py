"""Bouw de Moneybird btw-tarief-mapping (percentage -> tax_rate_id).

Eén bron voor zowel de OAuth-callback (`accounting_oauth.py`) als de
rebuild-management-command (COMMIT_2), zodat beide exact dezelfde sales-only
mapping produceren.

Belangrijk: `tax_rates.json` bevat zowel `sales_invoice` als `purchase_invoice`
tarieven met hetzelfde percentage. Voor verkoopfacturen mag alleen het
`sales_invoice`-id gebruikt worden (zie tripwire 2026-06-01 in het plan).
"""

from __future__ import annotations

from typing import Any


def build_sales_tax_rate_map(tax_rates_json: list[dict[str, Any]]) -> dict[str, str]:
    """Bouw een ``{percentage-string: tax_rate_id}`` mapping uit `tax_rates.json`.

    Filtert op ``tax_rate_type == "sales_invoice"``; purchase-tarieven worden
    overgeslagen. De sleutel blijft de rauwe percentage-string van Moneybird
    (bv. "9.0"); de lookup normaliseert die later met tolerantie.
    """
    tax_map: dict[str, str] = {}
    for tr in tax_rates_json:
        if tr.get("tax_rate_type") != "sales_invoice":
            continue
        pct = tr.get("percentage")
        if pct is not None:
            tax_map[str(pct)] = str(tr["id"])
    return tax_map

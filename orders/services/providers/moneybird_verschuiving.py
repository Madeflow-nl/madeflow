"""Moneybird: een verschuiving tussen betaalwijzen als memoriaal (``contant_teruggave.py``).

Boekt op precies de rekeningen waar ``daily_revenue_payment_sync`` de betalingen zet: het
grootboek van het gekozen kasboek (ook per kassalade), de bitcoin-rekening en de
tussenrekening. Niet via de oude ``ledger_accounts_mapping``: dan stond het contante geld
op een andere kas dan de dagomzet.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from core.exceptions import AccountingSyncError


def journal_entries(config: Any, export: dict[str, Any]) -> list[dict[str, str]]:
    """De memoriaalregels: positief is debet, negatief credit; moet op nul sluiten."""
    from orders.services.daily_revenue_payment_sync import _methode_sleutel, payment_target

    regels: list[dict[str, str]] = []
    som = Decimal("0")
    for pay in export.get("payment_breakdown") or []:
        bedrag = Decimal(str(pay.get("amount") or "0"))
        if bedrag == 0:
            continue
        som += bedrag
        _financial, ledger = payment_target(config, _methode_sleutel(pay))
        regels.append(
            {
                "ledger_account_id": ledger,
                "debit": str(bedrag if bedrag > 0 else 0),
                "credit": str(-bedrag if bedrag < 0 else 0),
            }
        )
    if som != 0 or not regels:
        raise AccountingSyncError("Moneybird verschuiving sluit niet op nul. Er is niets geboekt.")
    return regels


def push_verschuiving(config: Any, export: dict[str, Any]) -> str:
    """Zet het memoriaal; bestaat het kenmerk al, dan wordt dat document overgenomen."""
    from orders.services.providers import moneybird as mb

    regels = journal_entries(config, export)
    date_iso, kenmerk = export.get("date", ""), mb._daily_revenue_reference(export)
    bestaand = mb._find_general_journal_document_by_reference(config, date_iso, kenmerk)
    if bestaand is not None:
        return str(bestaand)
    resp = mb._request_with_retry(
        "POST",
        mb._api_url(config, "documents/general_journal_documents.json"),
        mb._get_headers(config),
        {
            "general_journal_document": {
                "date": date_iso,
                "reference": kenmerk,
                "general_journal_document_entries_attributes": regels,
            }
        },
    )
    if resp.status_code not in (200, 201):
        raise AccountingSyncError(
            f"Moneybird verschuiving aanmaken mislukt: {resp.status_code} {resp.text[:200]}"
        )
    return str(resp.json()["id"])

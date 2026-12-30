"""Welke facturen zijn in Exact volledig betaald (afgeletterd)? Alleen lezen (COMMIT_15).

Een openstaande post in ``cashflow/Receivables`` heeft een eigen ``EntryID``; het id van onze
verkoopboeking staat in ``TransactionEntryID`` (ketenproef 30 nov 2026 op de testserver:
boeking ``eaa0084b...``, post ``ae51ed96...``; spike-toets A las dat verkeerd). Na een
deelbetaling splitst Exact de post: de oude rij staat op ``IsFullyPaid=true``, de rest krijgt
een nieuwe rij, beide met hetzelfde ``TransactionEntryID``. Betaald is dus pas: minstens één rij
voor de boeking en geen enkele daarvan nog open. Een lege lijst bewijst niets.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from orders.services.providers import exact_client as client

RECEIVABLES = "cashflow/Receivables"
# Hoeveel boekingen per aanroep: houdt de filter-URL kort en het aantal aanroepen laag.
CHUNK = 20
_GUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def _rows(config: Any, entry_ids: list[str]) -> list[dict[str, Any]]:
    """Alle posten van deze boekingen, ook de gesplitste rest na een deelbetaling."""
    own = " or ".join(f"TransactionEntryID eq guid'{entry_id}'" for entry_id in entry_ids)
    return client.get_rows(
        config,
        f"{RECEIVABLES}?$select=EntryID,TransactionEntryID,IsFullyPaid&$filter={own}",
    )


def fully_paid_entry_ids(config: Any, entry_ids: Sequence[str]) -> set[str]:
    """De boeking-id's uit ``entry_ids`` die in Exact aantoonbaar volledig betaald zijn."""
    wanted = sorted({e.lower() for e in entry_ids if _GUID.match(e)})
    paid: set[str] = set()
    for start in range(0, len(wanted), CHUNK):
        chunk = wanted[start : start + CHUNK]
        seen: set[str] = set()
        still_open: set[str] = set()
        for row in _rows(config, chunk):
            entry_id = str(row.get("TransactionEntryID") or "").lower()
            if entry_id not in chunk:
                continue
            seen.add(entry_id)
            if not row.get("IsFullyPaid"):
                still_open.add(entry_id)
        paid |= seen - still_open
    return paid

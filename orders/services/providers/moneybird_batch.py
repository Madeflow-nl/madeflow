"""Read-only Moneybird-documenten in batches teruglezen via synchronization (drift-batch).

``POST .../<soort>/synchronization.json`` met ``{"ids": [...]}`` geeft de volledige
documenten terug, hooguit 100 per aanvraag. Geverifieerd op de testadministratie (spike
1 okt 2026): een onbekend numeriek id valt stil weg, het document is veld voor veld gelijk
aan de losse GET, ``id`` is tekst en de volgorde wordt niet bewaard. Een niet-numeriek id
kon de hele aanvraag een 400 geven; zulke id's gaan daarom niet mee (``skipped``) en de
caller leest ze los terug.

Alleen lezen: de enige aanvraag is de POST op ``synchronization.json``. Zie
``docs/features/reconciliatie.md`` (Batch-teruglees).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from core.exceptions import AccountingSyncError
from orders.services.providers import moneybird

# HTTP-helpers via de module aanroepen (niet als losse namen importeren): een test die
# moneybird._request_with_retry patcht, vangt zo ook de batch op en belt nooit echt.
BATCH_SIZE = 100

# Vaste set: de soort wordt nooit als vrije tekst in de URL gezet. Memorialen staan er
# bewust niet in (besluit 1 okt 2026, ze vallen op 29 nov uit het drift-venster).
SYNC_PATHS: dict[str, str] = {
    "sales_invoices": "sales_invoices/synchronization.json",
    "external_sales_invoices": "external_sales_invoices/synchronization.json",
}


@dataclass
class BatchResult:
    """Uitkomst van één batch-teruglees.

    ``documents``: gevraagd id -> document (alleen gevraagde id's). ``failed``: id -> reden
    voor id's waarvan de portie mislukte (caller: ``unchecked``). ``skipped``: niet-numerieke
    id's die niet meegingen (caller: losse terugval). ``calls``: gedane aanvragen.
    Een id dat in geen van de drie staat, kwam niet terug (caller: niet gevonden).
    """

    documents: dict[str, dict[str, Any]] = field(default_factory=dict)
    failed: dict[str, str] = field(default_factory=dict)
    skipped: set[str] = field(default_factory=set)
    calls: int = 0


def fetch_documents_by_ids(config: Any, kind: str, ids: Iterable[str]) -> BatchResult:
    """Haal de documenten van ``ids`` op in porties van ``BATCH_SIZE``.

    Contract: ``kind`` moet in ``SYNC_PATHS`` staan, anders ``ValueError`` zonder aanvraag.
    Zonder geldige credentials raised ``_get_headers`` een ``AccountingSyncError`` vóór de
    eerste aanvraag (fail-closed). Een mislukte portie (non-200, onverwachte vorm, 429 na
    retry) zet alleen de id's van die portie in ``failed``; eerdere porties blijven staan.
    """
    if kind not in SYNC_PATHS:
        raise ValueError(f"Onbekende Moneybird-batchsoort: {kind!r}")
    result = BatchResult()
    wanted: list[str] = []
    for raw in dict.fromkeys(str(i) for i in ids):
        if raw.isdigit():
            wanted.append(raw)
        else:
            result.skipped.add(raw)
    if not wanted:
        return result
    headers = moneybird._get_headers(config)
    url = moneybird._api_url(config, SYNC_PATHS[kind])
    for start in range(0, len(wanted), BATCH_SIZE):
        _fetch_portion(url, headers, wanted[start : start + BATCH_SIZE], result)
    return result


def _fetch_portion(
    url: str, headers: dict[str, str], portion: list[str], result: BatchResult
) -> None:
    """Eén aanvraag voor hooguit ``BATCH_SIZE`` id's; vult ``result`` aan."""
    result.calls += 1
    try:
        docs = _post_portion(url, headers, portion)
    except AccountingSyncError as exc:
        result.failed.update(dict.fromkeys(portion, str(exc)))
        return
    asked = set(portion)
    for doc in docs:
        doc_id = str(doc["id"])
        if doc_id in asked:
            result.documents[doc_id] = doc


def _post_portion(url: str, headers: dict[str, str], portion: list[str]) -> list[dict[str, Any]]:
    """POST op ``synchronization.json``; fail-closed op elke onverwachte respons."""
    resp = moneybird._request_with_retry("POST", url, headers, {"ids": portion})
    if resp.status_code != 200:
        raise AccountingSyncError(
            f"Moneybird batch-teruglees mislukt: {resp.status_code} {resp.text[:200]}"
        )
    body = resp.json()
    if not isinstance(body, list) or not all(isinstance(d, dict) and "id" in d for d in body):
        raise AccountingSyncError("Moneybird batch-teruglees: onverwachte respons-vorm")
    return body

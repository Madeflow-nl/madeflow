"""Moneybird: een kastelling als memoriaal (PLAN_MONEYBIRD_KASTELLINGEN COMMIT_2).

Moneybird staat buiten de afspraak van ADR-0022; alleen de tellingen gaan via de lijst, met
``MoneybirdCashCounts`` in ``registry._CASH_COUNTS``. Per telling één memoriaal
(``general_journal_documents``), kenmerk ``MFT<telling>``:
- afdracht: debet kruisposten, credit kas;
- tekort: debet kasverschillen, credit kas; overschot andersom.
De kas is het grootboek van het kasboek van de kassalade (``kasla_financial_accounts``), anders
van het kasboek van de dagomzet: daar zet de betaal-sync het contant ook op.

Opbouwen leest alleen de rekeningen die de koppeling al kent (``credentials``): het draait binnen
een transactie met de telling op slot, dus nooit een aanroep naar Moneybird. Opzoeken en boeken
herhalen niets zelf; de pogingen en "onbekend" van de lijst doen dat (ADR-0021).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import requests

from core.exceptions import AccountingSyncError
from orders.services.providers.contract import (
    DeliveryNoAnswer,
    DeliveryNotSent,
    DeliveryRefused,
    FoundBooking,
    ListBooking,
)

KRUISPOSTEN_KEY = "kruisposten_ledger_id"
KASVERSCHIL_KEY = "kasverschil_ledger_id"
JOURNAL = "memoriaal"
_CASH_KEY = "cash_financial_account_id"
_KASLA_KEY = "kasla_financial_accounts"
_PER_PAGE = 100
_CENT = Decimal("0.01")


def reference(number: int) -> str:
    return f"MFT{int(number)}"


def _ledgers(config: Any) -> dict[str, dict[str, Any]]:
    return {
        str(la.get("id", "")): la for la in (config.credentials or {}).get("ledger_accounts", [])
    }


def usable_ledger(config: Any, ledger_id: str) -> bool:
    """Een grootboek dat de koppeling kent en niet bij een kasboek of bank hoort."""
    ledger = _ledgers(config).get(str(ledger_id or ""))
    return ledger is not None and not ledger.get("financial_account_id")


def _kas_ledger(config: Any, la: str) -> str:
    """Het grootboek van het kasboek van deze kassalade, of van de dagomzet; leeg als onbekend."""
    creds = config.credentials or {}
    account = str((creds.get(_KASLA_KEY) or {}).get(la) or "") if la else ""
    account = account or str(creds.get(_CASH_KEY) or "")
    known = {str(a.get("id", "")) for a in creds.get("financial_accounts", [])}
    if not account or account not in known:
        return ""
    return next(
        (
            ledger_id
            for ledger_id, la_row in _ledgers(config).items()
            if str(la_row.get("financial_account_id") or "") == account
        ),
        "",
    )


def setup_missing(config: Any) -> list[str]:
    """Wat er aan de inrichting ontbreekt om tellingen te boeken; de dagomzet hangt er niet van af."""
    creds = config.credentials or {}
    errors = []
    for key, label in ((KRUISPOSTEN_KEY, "kruisposten"), (KASVERSCHIL_KEY, "kasverschillen")):
        if not usable_ledger(config, str(creds.get(key) or "")):
            errors.append(f"Kies onder Instellingen > Boekhouding de rekening voor {label}.")
    if not errors and str(creds.get(KRUISPOSTEN_KEY)) == str(creds.get(KASVERSCHIL_KEY)):
        errors.append("Kies voor kruisposten en kasverschillen twee verschillende rekeningen.")
    if not _kas_ledger(config, ""):
        errors.append(
            "Kies onder Instellingen > Boekhouding het kasboek voor de dagomzet en haal de "
            "rekeningen opnieuw op."
        )
    return errors


def _admin(config: Any) -> str:
    return str((config.credentials or {}).get("administration_id") or "")


def build(config: Any, entry: Any) -> ListBooking:
    """Het memoriaal voor deze telling. Puur: geen aanroep naar Moneybird."""
    if entry.tenant_id != config.tenant_id:
        raise AccountingSyncError("Moneybird kastelling: de regel is van een andere bakkerij.")
    creds = config.credentials or {}
    content = entry.content or {}
    la = str(content.get("kaslade") or "")
    kas = _kas_ledger(config, la)
    if not kas:
        raise AccountingSyncError(
            "Het kasboek van deze kassalade staat niet (meer) in Moneybird. Kies het opnieuw "
            "onder Instellingen > Boekhouding."
        )
    afdracht = Decimal(str(content.get("afdracht") or "0"))
    verschil = Decimal(str(content.get("verschil") or "0"))
    # Positief is debet. Een overschot (verschil positief) staat credit op kasverschillen.
    per: dict[str, Decimal] = {}
    if afdracht:
        per[str(creds[KRUISPOSTEN_KEY])] = afdracht
    if verschil:
        per[str(creds[KASVERSCHIL_KEY])] = -verschil
    per[kas] = per.get(kas, Decimal(0)) - (afdracht - verschil)
    per = {k: v.quantize(_CENT) for k, v in per.items() if v != 0}
    description = f"Kastelling MadeFlow {entry.booking_date.isoformat()}"
    lines = [
        {
            "ledger_account_id": ledger,
            "debit": str(amount) if amount > 0 else "0",
            "credit": str(-amount) if amount < 0 else "0",
            "description": description,
        }
        for ledger, amount in sorted(per.items())
    ]
    payload = {
        "general_journal_document": {
            "date": entry.booking_date.isoformat(),
            "reference": reference(entry.source),
            "general_journal_document_entries_attributes": lines,
        }
    }
    return ListBooking(
        administration=_admin(config),
        journal=JOURNAL,
        number=int(entry.source),
        booking_date=entry.booking_date,
        amounts=per,
        payload=payload,
        label=reference(entry.source),
    )


def _call(config: Any, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
    """Eén aanroep, zonder eigen herhaling; elke fout als een van de drie uitkomsten van de lijst."""
    from orders.services.providers.moneybird import _api_url, _get_headers

    try:
        headers = _get_headers(config)
        url = _api_url(config, path)
    except AccountingSyncError as exc:
        raise DeliveryNotSent(str(exc)) from exc
    try:
        resp = requests.request(method, url, headers=headers, json=body, timeout=30)
    except requests.RequestException as exc:
        if method == "GET":
            raise DeliveryNotSent(f"Moneybird gaf geen antwoord: {exc}") from exc
        raise DeliveryNoAnswer(f"Moneybird gaf geen antwoord: {exc}") from exc
    text = resp.text[:200]
    if resp.status_code in (401, 403):
        raise DeliveryRefused(f"Moneybird: geen toegang ({resp.status_code})", access_denied=True)
    if resp.status_code == 429:
        raise DeliveryNotSent("Moneybird: te veel aanroepen (429)", rate_limited=True)
    if resp.status_code >= 500:
        if method == "GET":
            raise DeliveryNotSent(f"Moneybird: serverfout {resp.status_code}")
        raise DeliveryNoAnswer(f"Moneybird: serverfout {resp.status_code} {text}")
    if resp.status_code not in (200, 201):
        raise DeliveryRefused(f"Moneybird weigerde het memoriaal: {resp.status_code} {text}")
    return resp.json()


def _amounts(doc: dict[str, Any]) -> dict[str, Decimal]:
    entries = doc.get("general_journal_document_entries")
    if not isinstance(entries, list):
        raise AccountingSyncError("Moneybird gaf een memoriaal zonder regels terug")
    per: dict[str, Decimal] = {}
    for row in entries:
        ledger = str(row.get("ledger_account_id") or "")
        amount = Decimal(str(row.get("debit") or "0")) - Decimal(str(row.get("credit") or "0"))
        per[ledger] = per.get(ledger, Decimal(0)) + amount
    return {k: v.quantize(_CENT) for k, v in per.items() if v != 0}


def find(config: Any, booking: ListBooking) -> FoundBooking | None:
    """Het memoriaal met dit kenmerk op de boekdatum; twee keer is weigeren."""
    day = booking.booking_date.strftime("%Y%m%d")
    docs = _call(
        config,
        "GET",
        f"documents/general_journal_documents.json?filter=period:{day}..{day}&per_page={_PER_PAGE}",
    )
    if not isinstance(docs, list):
        raise DeliveryNotSent("Moneybird gaf een onverwachte lijst van memorialen terug")
    if len(docs) >= _PER_PAGE:
        raise DeliveryNotSent(
            f"Op {booking.booking_date.isoformat()} staan {_PER_PAGE} of meer memorialen in "
            "Moneybird; MadeFlow kan niet zeker zeggen dat de telling er niet al staat."
        )
    label = reference(booking.number)
    matches = [d for d in docs if isinstance(d, dict) and d.get("reference") == label]
    if not matches:
        return None
    if len(matches) > 1:
        raise DeliveryRefused(
            f"Memoriaal {label} staat {len(matches)} keer in Moneybird; haal de dubbele weg."
        )
    doc = matches[0]
    try:
        day_found = date.fromisoformat(str(doc.get("date") or "")[:10])
    except ValueError:
        day_found = date.min
    return FoundBooking(reference=str(doc["id"]), booking_date=day_found, amounts=_amounts(doc))


def post(config: Any, booking: ListBooking) -> str:
    if not booking.administration or booking.administration != _admin(config):
        raise DeliveryNotSent("Moneybird: de administratie is gewisseld")
    doc = _call(config, "POST", "documents/general_journal_documents.json", booking.payload)
    if not isinstance(doc, dict) or not doc.get("id"):
        raise DeliveryNoAnswer("Moneybird gaf geen kenmerk terug")
    return str(doc["id"])


class MoneybirdCashCounts:
    """De vier telfuncties van ``accounting_delivery_kastelling.books_cash_counts``."""

    name = "moneybird"

    def cash_count_setup_missing(self, config: Any) -> list[str]:
        return setup_missing(config)

    def build_cash_count_booking(self, config: Any, entry: Any) -> ListBooking:
        return build(config, entry)

    def find_cash_count_booking(self, config: Any, booking: ListBooking) -> FoundBooking | None:
        return find(config, booking)

    def post_cash_count_booking(self, config: Any, booking: ListBooking) -> str:
        return post(config, booking)

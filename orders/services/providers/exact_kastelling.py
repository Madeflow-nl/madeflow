"""Exact Online: een kastelling als kasboeking in het kasboek (PLAN_EXACT_KASBOEK COMMIT_3).

De kas is de rekening van het kasboek; de telling boekt alleen wat de kas uit of in gaat:
- afdracht: de kas uit naar de rekening "afdracht naar de bank" (bij Ventoso 20000), tot het
  geld op de bank staat;
- tekort: de kas uit naar kasverschillen; overschot: de kas in vanaf kasverschillen.
Eén kasboek voor alle lades (keuze 7 dec 2026), dus de la van de telling doet er hier niet toe.
Contant betaalde kosten legt MadeFlow niet vast (keuze 3a): de telling boekt ze als tekort op
kasverschillen en de boekhouder boekt dat met een memoriaal over naar kosten (``CASH_EXPENSE``).
Exact kiest het boekstuknummer; MadeFlow vindt de telling terug op het kenmerk ``[MFK <id>]``.
Proef 7 dec 2026 (Proefadministratie, kasboek 10): afdracht -250 naar 2000 en tekort -5 naar 9200, kas 360 -> 105.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from core.exceptions import AccountingSyncError
from orders.services.providers import exact_client as client
from orders.services.providers import exact_daily_revenue as rev
from orders.services.providers.contract import FoundBooking, ListBooking
from orders.services.providers.exact_setup import (
    GL_TYPES_NOT_IN_GENERAL_JOURNAL,
    _lists,
    current_setup,
)

# De sleutel heet nog "kruisposten"; in de inrichting heet de rekening "afdracht naar de bank".
KASVERSCHIL_KEY = "kasverschil_account"
KRUISPOSTEN_KEY = "kruisposten_account"


def setup_missing(config: Any) -> list[str]:
    setup = current_setup(config)
    accounts = {a["id"]: a for a in _lists(config)["accounts"]}
    errors = []
    for key, label in (
        (KRUISPOSTEN_KEY, "afdracht naar de bank"),
        (KASVERSCHIL_KEY, "kasverschillen"),
    ):
        account = accounts.get(str(setup.get(key) or ""))
        if account is None or account["type"] in GL_TYPES_NOT_IN_GENERAL_JOURNAL:
            errors.append(f"Kies in de inrichting de rekening voor {label}.")
    return errors


def _source(config: Any, entry: Any) -> int:
    if entry.tenant_id != config.tenant_id:
        raise AccountingSyncError("Exact Online kastelling: de regel is van een andere bakkerij.")
    source = int(entry.source)
    if source <= 0:
        raise AccountingSyncError("Exact Online kastelling: geen geldige telling.")
    return source


def build(config: Any, entry: Any) -> ListBooking:
    """De kasboeking voor deze telling. Puur: geen aanroep naar Exact."""
    source = _source(config, entry)
    setup = current_setup(config)
    journal = rev._journal(setup.get("revenue_journal"))
    content = entry.content or {}
    afdracht = Decimal(str(content.get("afdracht") or "0"))
    verschil = Decimal(str(content.get("verschil") or "0"))
    amounts: dict[str, Decimal] = {}
    if afdracht:
        amounts[rev._key(str(setup[KRUISPOSTEN_KEY]), "")] = -afdracht
    if verschil:
        key = rev._key(str(setup[KASVERSCHIL_KEY]), "")
        amounts[key] = amounts.get(key, Decimal(0)) + verschil
    amounts = {k: v for k, v in amounts.items() if v != 0}
    day = f"{entry.booking_date.isoformat()}T00:00:00"
    mark = rev.marker(rev.MARK_CASH_COUNT, source)
    description = f"Kastelling MadeFlow {entry.booking_date.isoformat()} {mark}"
    return ListBooking(
        administration=client.get_division(config),
        journal=journal,
        number=source,
        booking_date=entry.booking_date,
        amounts=amounts,
        payload=rev.cash_entry(config, journal, amounts, day, description),
        label=mark,
    )


def find(config: Any, booking: ListBooking) -> FoundBooking | None:
    return rev.find_by_marker(
        config, booking.journal, rev.marker(rev.MARK_CASH_COUNT, booking.number)
    )


def post(config: Any, booking: ListBooking) -> str:
    return rev.post_list_booking(config, booking)

"""Teruglezen uit Exact Online (ADR-0021, aanvulling 26 november 2026).

Per administratie, elke nacht in de keten na het versturen:

1. ``sync/Financial/TransactionLines`` vanaf het bewaarde tijdstempel. Exact filtert alleen op
   tijdstempel; MadeFlow kiest zelf de boekingen met een aangekomen poging (kenmerk ``EntryID``).
2. ``sync/Deleted`` vanaf een eigen tijdstempel: verwijderde regels (soort 1).
3. Elke eigen boeking die in 1 voorkomt, waarvan een regel-id in 2 staat, of die nog nooit is
   teruggelezen: de boeking zelf (status) en haar regels (bedrag inclusief, btw van Exact, id).

Een terugleesrij komt er alleen bij als er iets veranderd is. Het tijdstempel schuift pas op
nadat alles tot dat punt is vastgelegd. Meldt, herstelt niets.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from django.core.cache import cache
from django.utils import timezone

from core.exceptions import AccountingSyncError
from orders.models import (
    AccountingDelivery,
    AccountingEntry,
    AccountingReadback,
    AccountingReadCursor,
)
from orders.services.accounting_delivery_state import arrived_delivery, sent_booking
from orders.services.providers import exact_client as client
from orders.services.providers import exact_daily_revenue as revenue
from orders.services.providers.contract import DeliveryRefused, ListBooking
from orders.services.providers.exact_vat import codes_for, vat_matches

SYNC_LINES = "sync/Financial/TransactionLines"
SYNC_DELETED = "sync/Deleted"
# Plafond per nacht en per soort; een nieuwe administratie loopt haar historie in delen door.
MAX_PAGES = 50
DELETED_LINE = 1
PROCESSED = 50
PROVIDER = "exact"
_GUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


@dataclass
class ReadbackResult:
    """Wat één run deed. ``not_read`` gevuld: (een deel) is niet teruggelezen, met de reden."""

    read: int = 0
    stored: int = 0
    not_read: str = ""
    complete: bool = True
    total: int = 0
    skipped: list[str] = field(default_factory=list)
    receipts: int = 0  # gelezen ontvangsten op facturen (exact_receipt_readback)


def _sync(
    config: Any, path: str, since: int, select: str
) -> tuple[list[dict[str, Any]], int, bool]:
    """Rijen sinds ``since``, hooguit ``MAX_PAGES`` pagina's. Geeft ook het nieuwe tijdstempel.

    Het tijdstempel is het hoogste van de gelezen pagina's: een afgebroken run begint de
    volgende keer na de laatste volledige pagina.
    """
    # Het tijdstempel is groter dan een Int32; Exact eist dan een L erachter (leesproef 26 nov).
    url = client.api_url(config, f"{path}?$filter=Timestamp gt {int(since)}L&$select={select}")
    prefix, rows, newest = client.api_url(config, ""), [], since
    for _ in range(MAX_PAGES):
        page, url = client.get_page(config, url)
        rows.extend(page)
        newest = max([newest, *(int(r.get("Timestamp") or 0) for r in page)])
        if not url:
            return rows, newest, True
        if not url.startswith(prefix):
            raise client.ExactRejected("Exact Online verwees naar een andere administratie")
    return rows, newest, False


def _arrived(config: Any, division: str) -> dict[str, AccountingDelivery]:
    """Per kenmerk de geldende aangekomen poging naar deze administratie.

    Geldend: de laatste sinds een verklaring "opnieuw versturen" (zoals de lijst zelf telt).
    """
    entries = (
        AccountingEntry.objects.dagomzet()
        .filter(
            tenant=config.tenant,
            deliveries__provider=PROVIDER,
            deliveries__state=AccountingDelivery.STATE_ARRIVED,
        )
        .distinct()
        .prefetch_related("deliveries__started")
    )
    found: dict[str, AccountingDelivery] = {}
    for entry in entries:
        delivery = arrived_delivery(entry)
        if delivery is not None and delivery.administration == division and delivery.reference:
            found[delivery.reference] = delivery
    return found


def _latest(config: Any, entry_ids: list[int]) -> dict[int, AccountingReadback]:
    rows = AccountingReadback.objects.filter(tenant=config.tenant, entry_id__in=entry_ids)
    return {row.entry_id: row for row in rows.order_by("created_at", "pk")}


def _read_entry(config: Any, reference: str) -> dict[str, Any] | None:
    """De boeking op kenmerk: status, bedragen, btw van Exact en regel-id's. ``None``: niet gevonden."""
    # Kasboeking (PLAN_EXACT_KASBOEK): de regels zoals verstuurd, zonder de tegenregels op de kas.
    head = client.get_rows(
        config,
        f"{revenue.CASH_ENTRIES}?$select=EntryID,Status&$filter=EntryID eq guid'{reference}'",
    )
    if not head:
        return None
    lines = client.get_rows(
        config,
        f"{revenue.CASH_LINES}?$select=ID,GLAccount,AmountFC,AmountVATFC,VATCode,Date"
        f"&$filter=EntryID eq guid'{reference}'",
    )
    vat: dict[str, Decimal] = defaultdict(Decimal)
    for line in lines:
        code = str(line.get("VATCode") or "").strip()
        if code:
            vat[code] += Decimal(str(line.get("AmountVATFC") or "0"))
    found = revenue._found(reference, lines)
    status = int(head[0].get("Status") or 0)
    return {
        "reference": reference,
        "status": (
            AccountingReadback.STATUS_PROCESSED
            if status == PROCESSED
            else AccountingReadback.STATUS_OPEN
        ),
        # Regels op meer dan één datum geven date.min: geen boekdatum, dan telt die van de regel.
        "booking_date": (
            None if not lines or found.booking_date == date.min else found.booking_date
        ),
        "amounts": found.amounts,
        "vat": dict(vat),
        "line_ids": sorted(str(line.get("ID") or "") for line in lines),
    }


class _EntryProblem(Exception):
    """Eén boeking is niet te lezen of te vergelijken; de rest van de run gaat door."""


def _gone_or_moved(config: Any, delivery: AccountingDelivery, current: str) -> dict[str, Any]:
    """Niet op id gevonden: staat hij er aantoonbaar niet, of onder een ander id?

    Opzoeken op het kenmerk in de omschrijving bewijst met de proef-aanroep dat lezen werkt; een
    lege lijst alleen is nooit "verdwenen".
    """
    # Alleen het nummer (voor het kenmerk) en het dagboek zijn nodig; de hele boeking opbouwen kan falen op een
    # latere inrichting en mag het teruglezen niet stilleggen.
    sent = sent_booking(delivery)
    booking = ListBooking(
        administration=delivery.administration,
        journal=delivery.journal,
        number=int(delivery.entry.source),
        booking_date=sent[0] if sent else delivery.entry.booking_date,
        amounts={},
    )
    # "Verdwenen" vraagt een vers leesbewijs, niet dat van het versturen van vanavond.
    cache.delete(f"{revenue.READ_PROOF_KEY}{client.get_division(config)}")
    try:
        found = revenue.find_list_booking(config, booking)
    except DeliveryRefused as exc:
        raise AccountingSyncError(str(exc)) from exc
    except revenue.MarkerConflict as exc:
        # Eén dubbel of verplaatst kenmerk: alleen deze boeking overslaan.
        raise _EntryProblem(f"Dagomzet {delivery.entry.source}: {exc}") from exc
    if found is None:
        return {"status": AccountingReadback.STATUS_GONE, "reference": current}
    read = _read_entry(config, found.reference)
    if read is None:
        raise _EntryProblem(
            f"Dagomzet {delivery.entry.source}: Exact Online gaf een boeking op kenmerk maar niet "
            "op id terug."
        )
    return read


def _store(config: Any, division: str, delivery: AccountingDelivery, read: dict[str, Any]) -> bool:
    """Voeg een terugleesrij toe als er iets veranderd is. ``True``: toegevoegd."""
    # audit: geen gebruikersactie - systeemwerk in de nachtketen
    entry = delivery.entry
    gone = read["status"] == AccountingReadback.STATUS_GONE
    sent = sent_booking(delivery)
    if sent is None and not gone:
        # Zonder snapshot (met de hand verklaard, of van vóór 26 nov): wat de stekker nu bouwt.
        try:
            built = revenue.build_list_booking(config, entry)
        except AccountingSyncError as exc:
            raise _EntryProblem(
                f"Dagomzet {entry.source}: niet te vergelijken, geen verstuurde stand ({exc})."
            ) from exc
        sent = (built.booking_date, built.amounts)
    amounts = {k: f"{v:.2f}" for k, v in sorted((read.get("amounts") or {}).items())}
    values = {
        "reference": read.get("reference") or delivery.reference,
        "status": read["status"],
        "booking_date": read.get("booking_date"),
        "amounts": amounts,
        "vat": {k: f"{v:.2f}" for k, v in sorted((read.get("vat") or {}).items())},
        "line_ids": read.get("line_ids") or [],
        "matches": sent is not None
        and not gone
        and read.get("amounts") == sent[1]
        and read.get("booking_date") == sent[0]
        # Bedrag gelijk maar btw met de hand aangepast: ook "anders" (keuze eigenaar 26 nov, 2a).
        and vat_matches(read.get("vat") or {}, sent[1], codes_for(config, delivery)),
    }
    last = _latest(config, [entry.pk]).get(entry.pk)
    # Een rij van een vorige poging telt niet als "ongewijzigd": deze poging krijgt haar eigen rij.
    mine = last is not None and last.created_at >= delivery.created_at
    if mine and all(getattr(last, k) == v for k, v in values.items()):
        return False
    AccountingReadback.objects.create(
        tenant=config.tenant, entry=entry, provider=PROVIDER, administration=division, **values
    )
    return True


def _to_check(
    config: Any, ours: dict[str, AccountingDelivery], changed: set[str], deleted: set[str]
) -> list[tuple[AccountingDelivery, str]]:
    """Welke boekingen opnieuw gelezen worden, met het kenmerk waaronder ze in Exact staan.

    Dat kenmerk is wat de laatste terugleesrij van déze poging vond (een boeking kan onder een
    ander kenmerk teruggevonden zijn), anders dat van de poging. Een rij van vóór de poging telt
    niet. Verdwenen blijft verdwenen tot er een nieuwe aangekomen poging is.
    """
    latest = _latest(config, [d.entry_id for d in ours.values()])
    picked = []
    for reference, delivery in ours.items():
        last = latest.get(delivery.entry_id)
        if last is not None and last.created_at < delivery.created_at:
            last = None  # de rij hoort bij een vorige poging; deze is nog nooit gelezen
        if last is not None and last.status == AccountingReadback.STATUS_GONE:
            continue
        current = last.reference.lower() if last is not None else reference.lower()
        lines = {str(i).lower() for i in last.line_ids or []} if last is not None else set()
        if last is None or current in changed or deleted & lines:
            picked.append((delivery, current))
    return picked


def read_back(config: Any) -> ReadbackResult:
    """Lees één administratie terug. Gooit nooit: wat niet lukte staat in ``not_read``."""
    # audit: geen gebruikersactie - systeemwerk in de nachtketen
    result = ReadbackResult()
    try:
        division = client.get_division(config)
    except AccountingSyncError as exc:
        return ReadbackResult(not_read=str(exc), complete=False)
    cursor, _ = AccountingReadCursor.objects.get_or_create(
        tenant=config.tenant, provider=PROVIDER, administration=division
    )
    ours = _arrived(config, division)
    result.total = len(ours)
    try:
        lines, lines_since, lines_done = _sync(
            config, SYNC_LINES, cursor.lines_since, "Timestamp,EntryID"
        )
        gone, deleted_since, deleted_done = _sync(
            config, SYNC_DELETED, cursor.deleted_since, "Timestamp,EntityKey,EntityType"
        )
        changed = {str(r.get("EntryID") or "").lower() for r in lines}
        deleted = {
            str(r.get("EntityKey") or "").lower()
            for r in gone
            if int(r.get("EntityType") or 0) == DELETED_LINE
        }
        hold = False
        for delivery, current in _to_check(config, ours, changed, deleted):
            if not _GUID.match(current):
                result.skipped.append(
                    f"Dagomzet {delivery.entry.source}: kenmerk {current[:40]} is geen Exact-id; "
                    "MadeFlow leest deze boeking niet terug. Controleer hem met de hand in Exact."
                )
                continue
            try:
                read = _read_entry(config, current) or _gone_or_moved(config, delivery, current)
                result.read += 1
                result.stored += _store(config, division, delivery, read)
            except _EntryProblem as exc:
                result.skipped.append(str(exc))
                # Niet vastgelegd: het tijdstempel blijft staan, zodat deze boeking elke nacht
                # terugkomt tot hij te vergelijken is (ADR-0021, aanvulling 26 nov).
                hold = True
        # Ontvangsten op facturen (open punt na COMMIT_12): dezelfde sync, eigen melding.
        from orders.services.providers.exact_receipt_readback import check_receipts

        result.receipts = check_receipts(config, division, changed, deleted)
    except AccountingSyncError as exc:
        result.not_read = f"{exc} ({result.read} van {result.total} eigen boekingen gelezen)"
        result.complete = False
        return result
    if not hold:
        cursor.lines_since, cursor.deleted_since = lines_since, deleted_since
    cursor.read_at = timezone.now()
    cursor.save(update_fields=["lines_since", "deleted_since", "read_at"])
    if not (lines_done and deleted_done):
        result.complete = False
        result.not_read = "nog niet alles gelezen; de volgende nacht gaat verder"
    return result

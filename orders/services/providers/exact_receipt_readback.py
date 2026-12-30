"""Ontvangsten op facturen teruglezen uit Exact Online (30 nov 2026, open punt na COMMIT_12).

Draait in ``exact_readback.read_back`` mee, op dezelfde sync-gegevens van die nacht: een
geboekte ontvangst wordt gelezen als hij nog nooit is teruggelezen, als een van zijn regels
veranderde, of als een van zijn regels verwijderd is. Exact is leidend: MadeFlow boekt een
verdwenen of gewijzigde ontvangst nooit opnieuw, maar meldt het de bakker, één keer per
verandering. Een lege uitkomst telt pas als "verdwenen" met een vers leesbewijs.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.core.cache import cache

from alerts.services import AlertService
from core.exceptions import AccountingSyncError
from orders.models import InvoiceReceipt
from orders.services.providers import exact_client as client
from orders.services.providers import exact_daily_revenue as revenue
from orders.services.providers.contract import DeliveryRefused
from orders.services.providers.exact_setup import ROLE_FOR_METHOD, current_setup

PROVIDER = "exact"
ALERT_TYPE = "exact_receipt_changed"


def _to_read(
    config: Any, division: str, changed: set[str], deleted: set[str]
) -> list[InvoiceReceipt]:
    rows = (
        InvoiceReceipt.objects.filter(
            tenant=config.tenant, provider=PROVIDER, administration=division
        )
        .exclude(booked_at=None)
        .exclude(external_id="")
        .exclude(readback_state=InvoiceReceipt.READ_GONE)
        .select_related("invoice")
    )
    picked = []
    for row in rows:
        lines = {str(i).lower() for i in row.readback_line_ids or []}
        if not row.readback_state or row.external_id.lower() in changed or lines & deleted:
            picked.append(row)
    return picked


def _proven_gone(config: Any) -> bool:
    """Lezen werkt aantoonbaar (vers bewijs), dus een lege uitkomst is echt "weg"."""
    cache.delete(f"{revenue.READ_PROOF_KEY}{client.get_division(config)}")
    journal = revenue._journal(current_setup(config).get("revenue_journal"))
    try:
        revenue._prove_read_access(config, journal)
    except DeliveryRefused as exc:
        raise AccountingSyncError(str(exc)) from exc
    return True


def _state(row: InvoiceReceipt, read: dict[str, Any] | None) -> str:
    """Kasboeking: de debiteur de kas in, bij niet-contant hetzelfde bedrag de kas weer uit."""
    if read is None:
        return InvoiceReceipt.READ_GONE
    amounts = sorted(Decimal(v) for v in (read.get("amounts") or {}).values())
    method = str(row.group).partition("@")[0]
    cash = ROLE_FOR_METHOD.get(method, method) == revenue.CASH_ROLE
    expected = [row.amount] if cash else sorted([row.amount, -row.amount])
    return InvoiceReceipt.READ_OK if amounts == expected else InvoiceReceipt.READ_CHANGED


def _tell_baker(row: InvoiceReceipt, state: str) -> None:
    invoice = row.invoice
    what = "verwijderd" if state == InvoiceReceipt.READ_GONE else "gewijzigd"
    AlertService.create(
        tenant=invoice.tenant,
        alert_type=ALERT_TYPE,
        title=f"Ontvangst {what} in Exact: factuur {invoice.invoice_number}",
        message=(
            f"MadeFlow boekte op factuur {invoice.invoice_number} een ontvangst van "
            f"€ {row.amount:.2f} (kenmerk [MFO {row.entry_number}] in de omschrijving). "
            f"In Exact is die boeking {what}. "
            "MadeFlow boekt hem niet opnieuw; controleer met je boekhouder of dat zo hoort."
        ),
        related_object_type="invoice",
        related_object_id=invoice.pk,
    )


def check_receipts(config: Any, division: str, changed: set[str], deleted: set[str]) -> int:
    """Lees de ontvangsten die het nodig hebben. Geeft het aantal gelezen ontvangsten.

    Een fout bij lezen gaat naar de aanroeper (``read_back``), die hem als "niet gelezen" meldt.
    """
    # audit: geen gebruikersactie - systeemwerk in de nachtketen; de bakker krijgt een melding
    from orders.services.providers.exact_readback import _read_entry

    count = 0
    for row in _to_read(config, division, changed, deleted):
        read = _read_entry(config, row.external_id)
        if read is None:
            _proven_gone(config)
        state = _state(row, read)
        if state != InvoiceReceipt.READ_OK and state != row.readback_state:
            _tell_baker(row, state)
        row.readback_state = state
        row.readback_line_ids = (read or {}).get("line_ids") or row.readback_line_ids
        row.save(update_fields=["readback_state", "readback_line_ids"])
        count += 1
    return count

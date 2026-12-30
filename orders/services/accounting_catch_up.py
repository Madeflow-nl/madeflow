"""Inhalen wat op de inrichting van de boekhoudkoppeling wachtte (ADR-0022).

Zolang de inrichtkaart onvolledig is boekt MadeFlow niets; facturen en dagomzet blijven op
'pending' staan. Na het opslaan van de inrichting, en elke nacht, worden ze alsnog aangeboden.
Wat voor de startdatum valt wordt daarbij 'buiten koppeling' (zie accounting_scope).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from orders.models import DailyRevenue, Invoice
from orders.services.accounting_sync import (
    get_accounting_config,
    sends_from_list,
    sync_daily_revenue,
    sync_invoice,
)
from orders.services.providers.registry import provider_for, uses_contract

if TYPE_CHECKING:
    from core.models import Tenant

# Exact staat 60 aanroepen per minuut toe; een boeking kost er enkele. De rest volgt 's nachts.
DEFAULT_LIMIT = 25


def _days_from_list(tenant: Tenant, config: Any, after_setup: bool) -> list[DailyRevenue]:
    """De dagomzet van een pakket dat vanaf de lijst verstuurt: de lijst kiest.

    Alleen na het opslaan van de inrichting, en niet als versturen op "alleen handmatig" staat;
    het nachtelijke herkanscommando verstuurt voor zo'n pakket geen dagomzet (de nachtrun doet
    dat). Eerst het vangnet, zodat een net gemaakte rij een regel heeft; weigeringen doen mee.
    """
    from orders.services.accounting_delivery_state import rows_to_deliver
    from orders.services.accounting_entries import capture_entries

    if not after_setup or config.sync_frequency == "off":
        return []
    capture_entries(tenant)
    return rows_to_deliver(tenant, include_refused=True)


def sync_waiting(
    tenant: Tenant, limit: int = DEFAULT_LIMIT, *, after_setup: bool = False, actor: Any = None
) -> dict[str, int]:
    """Bied wachtende facturen en dagomzet aan, oudste eerst. Geeft aantallen terug."""
    # audit: geen gebruikersactie - systeemwerk na het opslaan van de inrichting en 's nachts
    stats = {"offered": 0, "remaining": 0}
    config = get_accounting_config(tenant)
    if config is None or not uses_contract(config.provider):
        return stats
    if provider_for(config).setup_missing(config):
        return stats
    invoices = Invoice.objects.filter(tenant=tenant, accounting_sync_status="pending").order_by(
        "invoice_date", "pk"
    )
    if not provider_for(config).capabilities.invoices:
        # Wachtende facturen blijven wachten en tellen niet mee in de ronde.
        invoices = invoices.none()
    days: list[DailyRevenue]
    if sends_from_list(config):
        days = _days_from_list(tenant, config, after_setup)
    else:
        days = list(
            DailyRevenue.objects.filter(tenant=tenant, accounting_sync_status="pending").order_by(
                "date", "pk"
            )
        )
    total = invoices.count() + len(days)
    for invoice in invoices[:limit]:
        sync_invoice(invoice)
        stats["offered"] += 1
    for day in days[: max(limit - stats["offered"], 0)]:
        stop = sync_daily_revenue(day, origin="setup", actor=actor)
        stats["offered"] += 1
        if stop:
            break
    stats["remaining"] = total - stats["offered"]
    return stats

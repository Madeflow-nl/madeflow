"""De enige uitweg om rijen van de boekingenlijst te verwijderen (ADR-0021, regel 1).

De lijst is alleen-toevoegen: het model en de database weigeren wijzigen en verwijderen.
Twee handelingen moeten rijen wel kunnen weghalen: het verwijderen van een hele bakkerij
en de demo-reset. Alleen deze module zet de sessie-instelling waarmee de database een
DELETE toelaat, en zet hem daarna weer uit.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING

from django.db import connection, transaction

from orders.models.accounting_entry import (
    ALLOW_DELETE_SETTING,
    AccountingDelivery,
    AccountingEntry,
    AccountingReadback,
)

if TYPE_CHECKING:
    from core.models import Tenant


def _allow_delete(allowed: bool) -> None:
    """Zet de uitweg aan of uit voor de lopende transactie (alleen Postgres kent hem)."""
    if connection.vendor != "postgresql":
        return
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT set_config(%s, %s, true)", [ALLOW_DELETE_SETTING, "on" if allowed else "off"]
        )


def purge_accounting_list(tenant: Tenant, sources: Iterable[int] | None = None) -> int:
    """Verwijder de regels, pogingen en terugleesrijen van een bakkerij; met ``sources`` alleen die bronnen.

    Alleen voor ``platform_admin.tenant_service.delete_tenant`` en
    ``platform_admin.demo_seed.remove_demo_data``. Geeft het aantal verwijderde regels terug.
    """
    # audit: geen gebruikersactie - onderdeel van bakkerij verwijderen en de demo-reset
    with transaction.atomic():
        entries = AccountingEntry._base_manager.filter(tenant=tenant)
        if sources is not None:
            entries = entries.filter(source__in=list(sources))
        entry_ids = list(entries.values_list("pk", flat=True))
        if not entry_ids:
            return 0
        _allow_delete(True)
        deliveries = AccountingDelivery._base_manager.filter(tenant=tenant, entry_id__in=entry_ids)
        deliveries._raw_delete(deliveries.db)
        readbacks = AccountingReadback._base_manager.filter(tenant=tenant, entry_id__in=entry_ids)
        readbacks._raw_delete(readbacks.db)
        doomed = AccountingEntry._base_manager.filter(tenant=tenant, pk__in=entry_ids)
        doomed._raw_delete(doomed.db)
        _allow_delete(False)
    return len(entry_ids)

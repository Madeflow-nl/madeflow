"""Met de hand verklaren: de uitweg van beheer voor een regel die niet vanzelf aankomt.

ADR-0021 regel 4. Twee verklaringen, elk een nieuwe rij in de pogingentabel met de naam van wie
het deed: "aangekomen, kenmerk X" (met de hand geboekt, of het staat al in de administratie)
en "staat daar niet, opnieuw versturen". De rij krijgt de administratie en het dagboek die nu
zijn ingesteld; een eerdere poging naar een andere plek houdt het versturen daarna niet meer tegen.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db import transaction

from core.exceptions import AccountingSyncError
from orders.models import (
    AccountingConfig,
    AccountingDelivery,
    AccountingEntry,
    AccountingSyncLog,
    DailyRevenue,
)
from orders.services.accounting_delivery_state import (
    ARRIVED,
    DECLARED,
    FAILED,
    SELF_BOOKED,
    STARTED,
    entry_state,
    source_place,
)
from orders.services.accounting_scope import SELF_BOOKED as SELF_BOOKED_STATUS
from orders.services.accounting_scope import in_other_package
from orders.services.providers.registry import provider_for, uses_contract

if TYPE_CHECKING:
    from core.models import Tenant


def _place(config: AccountingConfig | None) -> tuple[str, str]:
    if config is None or not uses_contract(config.provider):
        raise AccountingSyncError("Deze bakkerij heeft geen pakket dat vanaf de lijst verstuurt.")
    administration, journal = provider_for(config).list_place(config)
    if not administration or not journal:
        raise AccountingSyncError("Er is geen administratie of dagboek ingesteld; richt eerst in.")
    return administration, journal


def _declare(
    tenant: Tenant, source: int, name: str, state: str, reference: str, reason: str
) -> AccountingDelivery:
    name = name.strip()
    if not name:
        raise AccountingSyncError("Geef de naam van wie dit verklaart.")
    config = AccountingConfig.objects.filter(tenant=tenant).first()
    place = _place(config)
    assert config is not None  # noqa: S101
    with transaction.atomic():
        row = DailyRevenue.objects.select_for_update().filter(pk=source, tenant=tenant).first()
        if row is None:
            raise AccountingSyncError("Deze bakkerij heeft geen dagomzet met dit nummer.")
        entry = (
            AccountingEntry.objects.dagomzet()
            .filter(tenant=tenant, source=source)
            .order_by("-sequence")
            .first()
        )
        if entry is None or entry.withdrawn:
            raise AccountingSyncError("Deze dagomzet heeft geen geldende boekingsregel.")
        if in_other_package(row, config):
            # Geboekt in het oude pakket (pakketwissel): verklaren zou pakket en kenmerk
            # overschrijven of hem opnieuw laten versturen (koude blik 6a-6c).
            raise AccountingSyncError(
                f"Deze dagomzet staat al in een ander pakket ({row.accounting_provider}); "
                "hier valt niets te verklaren."
            )
        current = entry_state(entry)
        if current == SELF_BOOKED or row.accounting_sync_status == SELF_BOOKED_STATUS:
            # Eindstand bij ontkoppelen (COMMIT_6d): de bakker boekt hem zelf.
            raise AccountingSyncError(
                "Deze dagomzet boekt de bakker zelf (ontkoppeld); hier valt niets te verklaren."
            )
        if current == STARTED:
            raise AccountingSyncError("Er loopt een poging; probeer het over een kwartier opnieuw.")
        if state == ARRIVED and current == ARRIVED and source_place(tenant.pk, source) == place:
            # Ook na "verwijderd uit het pakket": dat sluit de bakker zelf af met Klopt zo; de
            # administratie is van de klant (keuze eigenaar 29 nov, 1a, na de koude blik over 6j).
            raise AccountingSyncError("Deze regel staat al als aangekomen.")
        delivery = AccountingDelivery.objects.create(
            tenant=tenant,
            entry=entry,
            provider=config.provider,
            administration=place[0],
            journal=place[1],
            state=state,
            reason_code=DECLARED,
            reason=f"{reason} Verklaard door {name}.",
            reference=reference,
            origin="admin",
        )
        if state == ARRIVED:
            row.mark_synced(reference, provider=config.provider)
        else:
            row.accounting_sync_status = "failed"
            row.accounting_external_id = ""
            row.save(
                update_fields=["accounting_sync_status", "accounting_external_id", "updated_at"]
            )
        AccountingSyncLog.objects.create(
            daily_revenue=row,
            record_type="daily_revenue",
            status="synced" if state == ARRIVED else "failed",
            error_message="" if state == ARRIVED else delivery.reason,
            provider=config.provider,
        )
    return delivery


def declare_arrived(
    tenant: Tenant, source: int, *, reference: str, name: str
) -> AccountingDelivery:
    """ "Staat in de administratie, kenmerk X": de regel telt als aangekomen."""
    # audit: de pogingentabel is het logboek; de rij draagt de naam van wie het verklaarde
    reference = reference.strip()
    if not reference:
        raise AccountingSyncError("Geef het kenmerk van de boeking in het pakket.")
    return _declare(tenant, source, name, ARRIVED, reference, "Met de hand geboekt.")


def declare_resend(tenant: Tenant, source: int, *, name: str) -> AccountingDelivery:
    """ "Staat daar niet, opnieuw versturen": de volgende run probeert het weer.

    Geweigerd voor een regel die na aankomst uit het pakket is verwijderd (keuze eigenaar 26 nov,
    1a): boekte de bakker hem zelf terug, dan zou MadeFlow hem dubbel boeken, want opzoeken gaat
    op het eigen boekstuknummer en een handboeking heeft meestal een ander.
    """
    # audit: de pogingentabel is het logboek; de rij draagt de naam van wie het verklaarde
    from orders.services.accounting_readback_notice import gone_after_arrival

    entry = (
        AccountingEntry.objects.dagomzet()
        .filter(tenant=tenant, source=source)
        .order_by("-sequence")
        .first()
    )
    administration = _place(AccountingConfig.objects.filter(tenant=tenant).first())[0]
    if entry is not None and gone_after_arrival(entry, administration):
        raise AccountingSyncError(
            "Deze boeking is na aankomst uit het pakket verwijderd. Opnieuw versturen kan een "
            "dubbele boeking geven; de bakker boekt hem zelf terug en zegt Klopt zo op de kaart."
        )
    return _declare(
        tenant, source, name, FAILED, "", "Staat niet in het pakket; opnieuw versturen."
    )

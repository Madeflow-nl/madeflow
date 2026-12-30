"""Een kastelling als boekingsregel: afdracht naar de bank en kasverschil (PLAN_KASLADES 6b).

Een telling verandert nooit meer (de ketting), dus een telling krijgt hooguit één regel, met
volgnummer 1. Alleen tellingen vanaf ``AccountingConfig.tellingen_vanaf`` en met een boekdatum
vanaf ``list_from`` (keuze eigenaar 3a: nooit met terugwerkende kracht). Een telling zonder
afdracht en zonder verschil heeft niets te boeken en krijgt geen regel.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.db import IntegrityError, transaction
from django.utils import timezone

from orders.models import AccountingConfig, AccountingEntry
from orders.services import accounting_entries as entries

FIELD_VERSION = 1
_CENT = Decimal("0.01")


def _content(telling: Any) -> dict[str, str]:
    la = telling.kaslade
    return {
        "kaslade": "" if la is None or la.standaard else str(la.pk),
        "afdracht": str(Decimal(telling.bankafdracht).quantize(_CENT)),
        "verschil": str(Decimal(telling.verschil).quantize(_CENT)),
        "restbedrag": str(Decimal(telling.restbedrag).quantize(_CENT)),
    }


def _in_scope(config: AccountingConfig | None, telling: Any) -> bool:
    if config is None or config.list_from is None:
        return False
    day = timezone.localdate(telling.geteld_op)
    return telling.geteld_op >= config.tellingen_vanaf and day >= config.list_from


def kastelling_entries(tenant_id: int, telling_id: int) -> Any:
    return AccountingEntry.objects.kastellingen().filter(tenant_id=tenant_id, source=telling_id)


def record_kastelling_entry(telling: Any) -> entries.EntryResult:
    """Leg deze telling vast als boekingsregel, of zeg waarom niet."""
    # audit: geen gebruikersactie - de telling is al gelogd; de lijst schrijft alleen mee
    from kassa.models import Kastelling

    with transaction.atomic():
        # Geen select_related: PostgreSQL weigert FOR UPDATE op de lege kant van een outer join.
        row = (
            Kastelling.objects.select_for_update()
            .filter(pk=telling.pk, tenant_id=telling.tenant_id)
            .first()
        )
        if row is None:
            return entries.EntryResult(None, entries.MISSING)
        existing = kastelling_entries(row.tenant_id, row.pk).first()
        if existing is not None:
            return entries.EntryResult(existing, entries.UNCHANGED)
        config = AccountingConfig.objects.filter(tenant_id=row.tenant_id).first()
        content = _content(row)
        nothing = Decimal(content["afdracht"]) == 0 and Decimal(content["verschil"]) == 0
        if nothing or not _in_scope(config, row):
            return entries.EntryResult(None, entries.OUT_OF_SCOPE)
        day = timezone.localdate(row.geteld_op)
        fields: dict[str, Any] = {
            "field_version": FIELD_VERSION,
            "kind": AccountingEntry.KIND_CASH_COUNT,
            "revenue_date": day,
            "booking_date": day,
            "location_ref": None,
            "content": content,
            "total_incl_vat": Decimal(content["afdracht"]),
        }
        fields["fingerprint"] = entries._fingerprint(fields)
        try:
            with transaction.atomic():
                entry = AccountingEntry.objects.create(
                    tenant_id=row.tenant_id, source=row.pk, sequence=1, **fields
                )
        except IntegrityError:
            winner = kastelling_entries(row.tenant_id, row.pk).first()
            return entries.EntryResult(winner, entries.UNCHANGED)
        return entries.EntryResult(entry, entries.CREATED)

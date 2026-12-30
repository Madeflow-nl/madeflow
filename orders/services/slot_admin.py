"""Beheer-service voor PickupSlot (backoffice instellingen-tab, COMMIT_4b).

Bevat de business rules voor blok-CRUD als fail-closed vangnet achter de Form-laag
(ADR-0002 R2): start_time < end_time en geen overlap binnen (locatie, weekdag). Een
caller die de Form overslaat (management command, shell, toekomstige code) krijgt
dezelfde validatie. Order verwijst niet met een FK naar PickupSlot, dus deleten is veilig.
"""

from __future__ import annotations

from datetime import datetime, time
from typing import TYPE_CHECKING

from django.core.exceptions import ValidationError
from django.db import transaction

from orders.models import PickupSlot

if TYPE_CHECKING:
    from datetime import time as time_type

    from core.models import Tenant
    from orders.models import PickupLocation

VALID_BLOCK_MINUTES = (30, 60, 90)


def _assert_valid_window(start_time: time_type, end_time: time_type) -> None:
    """Faal als de starttijd niet voor de eindtijd ligt."""
    if start_time >= end_time:
        raise ValidationError("Eindtijd moet na de starttijd liggen.")


def _assert_no_overlap(
    tenant: Tenant,
    location: PickupLocation,
    weekday: int,
    start_time: time_type,
    end_time: time_type,
    *,
    exclude_pk: int | None = None,
) -> None:
    """Faal als het venster overlapt met een bestaand blok voor (locatie, weekdag).

    Twee vensters [s1, e1) en [s2, e2) overlappen als ``s1 < e2 and s2 < e1``.
    """
    existing = PickupSlot.objects.for_tenant(tenant).filter(location=location, weekday=weekday)
    if exclude_pk is not None:
        existing = existing.exclude(pk=exclude_pk)
    for slot in existing:
        if start_time < slot.end_time and slot.start_time < end_time:
            raise ValidationError(
                f"Dit blok overlapt met een bestaand blok "
                f"({slot.start_time:%H:%M}-{slot.end_time:%H:%M})."
            )


def create_slot(
    tenant: Tenant,
    location: PickupLocation,
    weekday: int,
    start_time: time_type,
    end_time: time_type,
    capacity_override: int | None = None,
) -> PickupSlot:
    """Maak een nieuw tijdsblok aan na fail-closed validatie."""
    _assert_valid_window(start_time, end_time)
    _assert_no_overlap(tenant, location, weekday, start_time, end_time)
    return PickupSlot.objects.create(
        tenant=tenant,
        location=location,
        weekday=weekday,
        start_time=start_time,
        end_time=end_time,
        capacity_override=capacity_override,
    )


def update_slot(
    slot: PickupSlot,
    weekday: int,
    start_time: time_type,
    end_time: time_type,
    capacity_override: int | None = None,
) -> PickupSlot:
    """Werk een bestaand tijdsblok bij na fail-closed validatie (zichzelf uitgesloten)."""
    _assert_valid_window(start_time, end_time)
    _assert_no_overlap(
        slot.tenant,
        slot.location,
        weekday,
        start_time,
        end_time,
        exclude_pk=slot.pk,
    )
    slot.weekday = weekday
    slot.start_time = start_time
    slot.end_time = end_time
    slot.capacity_override = capacity_override
    slot.save(
        update_fields=["weekday", "start_time", "end_time", "capacity_override", "updated_at"]
    )
    return slot


def delete_slot(slot: PickupSlot) -> None:
    """Verwijder een tijdsblok. Veilig: Order heeft geen FK naar PickupSlot."""
    slot.delete()


def toggle_location_slots(location: PickupLocation, enabled: bool) -> None:
    """Zet tijdsblokken aan of uit voor een locatie."""
    location.time_slots_enabled = enabled
    location.save(update_fields=["time_slots_enabled"])


def _assert_valid_block_minutes(block_minutes: int) -> None:
    """Faal fail-closed als de bloklengte niet 30, 60 of 90 minuten is."""
    if block_minutes not in VALID_BLOCK_MINUTES:
        raise ValidationError(f"Bloklengte moet 30, 60 of 90 minuten zijn (kreeg {block_minutes}).")


def slots_for_window(
    open_from: str, open_until: str, block_minutes: int
) -> list[tuple[time, time]]:
    """Verdeel een openingsvenster in opeenvolgende blokken (pure functie, geen DB).

    Parseert ``HH:MM``-strings, deelt ``[from, until)`` in blokken van ``block_minutes``
    en neemt een laatste (mogelijk korter) restblok mee. Een leeg of niet-positief
    venster levert een lege lijst. Valideert ``block_minutes`` fail-closed.
    """
    _assert_valid_block_minutes(block_minutes)
    start = datetime.strptime(open_from, "%H:%M").time()
    end = datetime.strptime(open_until, "%H:%M").time()
    start_min = start.hour * 60 + start.minute
    end_min = end.hour * 60 + end.minute
    blocks: list[tuple[time, time]] = []
    cur = start_min
    while cur < end_min:
        nxt = min(cur + block_minutes, end_min)
        blocks.append((time(cur // 60, cur % 60), time(nxt // 60, nxt % 60)))
        cur = nxt
    return blocks


def generate_slots_for_day(
    tenant: Tenant,
    location: PickupLocation,
    weekday: int,
    block_minutes: int,
    *,
    overwrite: bool = False,
) -> list[PickupSlot]:
    """Genereer blokken voor één weekdag uit ``location.opening_schedule``.

    Gesloten of leeg = lege lijst (dag ongemoeid). Met ``overwrite`` worden de
    bestaande blokken van die (locatie, weekdag) eerst verwijderd; zonder ``overwrite``
    is een dag die al blokken heeft een no-op (geen stille dubbele/overlappende blokken).
    Gegenereerde blokken erven de capaciteit (``capacity_override=None``).
    """
    _assert_valid_block_minutes(block_minutes)
    day = (location.opening_schedule or {}).get(str(weekday), {})
    if not day.get("open"):
        return []
    windows = slots_for_window(day["from"], day["until"], block_minutes)
    if not windows:
        return []
    existing = PickupSlot.objects.for_tenant(tenant).filter(location=location, weekday=weekday)
    if overwrite:
        existing.delete()
    elif existing.exists():
        return []
    slots = [
        PickupSlot(
            tenant=tenant,
            location=location,
            weekday=weekday,
            start_time=start_time,
            end_time=end_time,
            capacity_override=None,
        )
        for start_time, end_time in windows
    ]
    return PickupSlot.objects.bulk_create(slots)


def generate_slots_for_week(
    tenant: Tenant,
    location: PickupLocation,
    block_minutes: int,
    *,
    overwrite: bool = False,
) -> list[PickupSlot]:
    """Genereer blokken voor de hele week (weekdag 1-7) in één transactie."""
    _assert_valid_block_minutes(block_minutes)
    created: list[PickupSlot] = []
    with transaction.atomic():
        for weekday in range(1, 8):
            created.extend(
                generate_slots_for_day(
                    tenant, location, weekday, block_minutes, overwrite=overwrite
                )
            )
    return created


def copy_slots_from_day(
    tenant: Tenant,
    location: PickupLocation,
    source_weekday: int,
    target_weekday: int,
    *,
    overwrite: bool = False,
) -> list[PickupSlot]:
    """Kopieer de blokken van ``source_weekday`` naar ``target_weekday`` (incl. capaciteit).

    ``source == target`` is een veilige no-op (geen wis-actie). Een doeldag die al
    blokken heeft wordt alleen vervangen met ``overwrite=True`` (anders no-op, geen stil
    overschrijven); de doeldag wordt dan binnen één transactie eerst leeggemaakt.
    """
    if source_weekday == target_weekday:
        return []
    source_slots = list(
        PickupSlot.objects.for_tenant(tenant).filter(location=location, weekday=source_weekday)
    )
    with transaction.atomic():
        existing = PickupSlot.objects.for_tenant(tenant).filter(
            location=location, weekday=target_weekday
        )
        if existing.exists():
            if not overwrite:
                return []
            existing.delete()
        new_slots = [
            PickupSlot(
                tenant=tenant,
                location=location,
                weekday=target_weekday,
                start_time=slot.start_time,
                end_time=slot.end_time,
                capacity_override=slot.capacity_override,
            )
            for slot in source_slots
        ]
        return PickupSlot.objects.bulk_create(new_slots)

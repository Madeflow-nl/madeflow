"""Redis soft-hold voor slot-keuze in checkout.

Terwijl een klant in checkout een tijdsblok kiest, houdt een soft-hold een
plek vast voor ``SLOT_HOLD_TTL_SECONDS`` (10 min, industrie-standaard
Shopify/Eventbrite/OpenTable; hardcoded, geen setting). De eerste claim per
(slot, sessie) is atomisch via ``cache.add`` (SETNX). De key-prefix bevat het
tenant-id zodat holds tussen bakkerijen nooit lekken.

Holds zijn *advisory*: ze voeden ``is_slot_available`` (COMMIT_2) met een
hold-aantal, maar de harde capaciteit-gate is ``select_for_update`` op de
bestaande PickupSlot-rij bij submit.

Backend-noot: het project gebruikt Django's ingebouwde cache-backends
(LocMemCache in test, DatabaseCache in dev, RedisCache in prod). Die bieden
geen key-SCAN, dus ``active_holds_count`` telt via een per-slot index-set van
actieve session_keys in plaats van een Redis SCAN. De samengestelde mutaties en indexopruiming delen in productie een
PostgreSQL-mutex per tenant; lokaal beschermt een procesmutex de LocMem-cache.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.core.cache import cache

from core.services.ip_bucket import ip_bucket
from orders.services.slot_hold_lock import serialized_hold

if TYPE_CHECKING:
    from datetime import date as date_type
    from datetime import time as time_type

    from core.models import Tenant
    from orders.models import PickupLocation

SLOT_HOLD_TTL_SECONDS = 600
SLOT_HOLD_KEY_PREFIX = "slot_hold"
SLOT_HOLD_INDEX_PREFIX = "slot_hold_index"
# BakteamROOD okt 2026 (B8): een sessie houdt hooguit één blok per bakkerij vast
# (een nieuw blok laat het vorige los), en alle sessies vanaf één IP samen hooguit
# SLOT_HOLDS_PER_IP blokken. Zonder grens kon een script de blokken vol zetten met
# nep-holds, want elk verzoek zonder cookie is een nieuwe sessie. Eigen code, dus
# ook actief als de ratelimit uit staat (RATELIMIT_ENABLE=False in dev/test).
SLOT_HOLDS_PER_IP = 3
_CURRENT_PREFIX = "slot_hold_current"
_IP_PREFIX = "slot_hold_ip"


def _slot_scope(
    tenant_id: int,
    location_id: int,
    date: date_type,
    slot_start: time_type,
) -> str:
    """Stabiele scope-string voor een (tenant, locatie, datum, blok)."""
    return f"{tenant_id}:{location_id}:{date.isoformat()}:{slot_start:%H%M}"


def _make_key(
    tenant_id: int,
    location_id: int,
    date: date_type,
    slot_start: time_type,
    session_key: str,
) -> str:
    """Per-sessie hold-key, uniek per (slot, sessie)."""
    scope = _slot_scope(tenant_id, location_id, date, slot_start)
    return f"{SLOT_HOLD_KEY_PREFIX}:{scope}:{session_key}"


def _index_key(
    tenant_id: int,
    location_id: int,
    date: date_type,
    slot_start: time_type,
) -> str:
    """Index-key die de set actieve session_keys voor een blok bevat."""
    scope = _slot_scope(tenant_id, location_id, date, slot_start)
    return f"{SLOT_HOLD_INDEX_PREFIX}:{scope}"


def _index_add(
    tenant: Tenant,
    location: PickupLocation,
    date: date_type,
    slot_start: time_type,
    session_key: str,
) -> None:
    """Voeg een session_key toe aan de index-set en ververs de TTL."""
    key = _index_key(tenant.id, location.id, date, slot_start)
    sessions: set[str] = set(cache.get(key) or set())
    sessions.add(session_key)
    cache.set(key, sessions, timeout=SLOT_HOLD_TTL_SECONDS)


def _index_remove(
    tenant: Tenant,
    location: PickupLocation,
    date: date_type,
    slot_start: time_type,
    session_key: str,
) -> None:
    """Verwijder een session_key uit de index-set; wis de set als hij leeg is."""
    key = _index_key(tenant.id, location.id, date, slot_start)
    sessions: set[str] = set(cache.get(key) or set())
    sessions.discard(session_key)
    if sessions:
        cache.set(key, sessions, timeout=SLOT_HOLD_TTL_SECONDS)
    else:
        cache.delete(key)


@serialized_hold
def claim_hold(
    tenant: Tenant,
    location: PickupLocation,
    date: date_type,
    slot_start: time_type,
    session_key: str,
    client_ip: str | None = None,
) -> bool:
    """Claim een soft-hold voor deze sessie op dit blok.

    Atomisch via ``cache.add`` (SETNX): een eerste claim zet de key, een
    herhaalde claim door dezelfde sessie laat de bestaande TTL ongemoeid
    (verlengen is de taak van ``extend_hold``). Idempotent: returnt True zolang
    de hold voor deze sessie bestaat. Verschillende sessies houden onafhankelijk
    een hold; de capaciteit-gate (COMMIT_6) bepaalt of dat mag.

    Kiest de sessie een ander blok, dan laat dit het vorige los (één hold per
    sessie per bakkerij). Met *client_ip*: houden andere sessies vanaf dat IP al
    ``SLOT_HOLDS_PER_IP`` blokken vast, dan geen hold en ``False``.
    """
    if client_ip and _ip_holds_elsewhere(tenant.id, client_ip, session_key) >= SLOT_HOLDS_PER_IP:
        return False
    slot = (location.id, date, slot_start)
    _release_previous(tenant.id, session_key, slot)
    key = _make_key(tenant.id, location.id, date, slot_start, session_key)
    cache.add(key, "1", timeout=SLOT_HOLD_TTL_SECONDS)
    _index_add(tenant, location, date, slot_start, session_key)
    cache.set(_current_key(tenant.id, session_key), slot, timeout=SLOT_HOLD_TTL_SECONDS)
    if client_ip:
        _ip_record(tenant.id, client_ip, session_key, slot)
        cache.set(_session_ip_key(tenant.id, session_key), client_ip, SLOT_HOLD_TTL_SECONDS)
    return cache.get(key) is not None


_Slot = tuple[int, "date_type", "time_type"]


def _current_key(tenant_id: int, session_key: str) -> str:
    return f"{_CURRENT_PREFIX}:{tenant_id}:{session_key}"


def _ip_key(tenant_id: int, client_ip: str) -> str:
    return f"{_IP_PREFIX}:{tenant_id}:{ip_bucket(client_ip)}"


def _session_ip_key(tenant_id: int, session_key: str) -> str:
    return f"{_IP_PREFIX}_sessie:{tenant_id}:{session_key}"


def _hold_alive(tenant_id: int, session_key: str, slot: _Slot) -> bool:
    location_id, date, slot_start = slot
    return cache.get(_make_key(tenant_id, location_id, date, slot_start, session_key)) is not None


def _release_previous(tenant_id: int, session_key: str, slot: _Slot) -> None:
    """Laat het vorige blok van deze sessie los als ze een ander blok kiest."""
    previous = cache.get(_current_key(tenant_id, session_key))
    if previous is None or tuple(previous) == slot:
        return
    location_id, date, slot_start = previous
    cache.delete(_make_key(tenant_id, location_id, date, slot_start, session_key))
    index_key = _index_key(tenant_id, location_id, date, slot_start)
    sessions: set[str] = set(cache.get(index_key) or set())
    sessions.discard(session_key)
    if sessions:
        cache.set(index_key, sessions, timeout=SLOT_HOLD_TTL_SECONDS)
    else:
        cache.delete(index_key)


def _ip_holds_elsewhere(tenant_id: int, client_ip: str, session_key: str) -> int:
    """Levende holds van ANDERE sessies vanaf dit IP bij deze bakkerij."""
    holds: dict[str, _Slot] = dict(cache.get(_ip_key(tenant_id, client_ip)) or {})
    return sum(
        1
        for holder, slot in holds.items()
        if holder != session_key and _hold_alive(tenant_id, holder, slot)
    )


def _ip_record(tenant_id: int, client_ip: str, session_key: str, slot: _Slot) -> None:
    holds: dict[str, _Slot] = {
        holder: held
        for holder, held in dict(cache.get(_ip_key(tenant_id, client_ip)) or {}).items()
        if _hold_alive(tenant_id, holder, held)
    }
    holds[session_key] = slot
    cache.set(_ip_key(tenant_id, client_ip), holds, timeout=SLOT_HOLD_TTL_SECONDS)


@serialized_hold
def extend_hold(
    tenant: Tenant,
    location: PickupLocation,
    date: date_type,
    slot_start: time_type,
    session_key: str,
) -> bool:
    """Verleng de TTL van een bestaande hold (heartbeat).

    Returnt False als de hold al verlopen of nooit geclaimd is; maakt dan geen
    ghost-hold aan. Ververst ook het huidige blok en de IP-administratie, anders
    verliep de IP-grens terwijl de hold zelf bleef leven.
    """
    key = _make_key(tenant.id, location.id, date, slot_start, session_key)
    if cache.get(key) is None:
        return False
    cache.set(key, "1", timeout=SLOT_HOLD_TTL_SECONDS)
    _index_add(tenant, location, date, slot_start, session_key)
    slot = (location.id, date, slot_start)
    cache.set(_current_key(tenant.id, session_key), slot, timeout=SLOT_HOLD_TTL_SECONDS)
    client_ip = cache.get(_session_ip_key(tenant.id, session_key))
    if client_ip:
        _ip_record(tenant.id, client_ip, session_key, slot)
        cache.set(_session_ip_key(tenant.id, session_key), client_ip, SLOT_HOLD_TTL_SECONDS)
    return True


@serialized_hold
def release_hold(
    tenant: Tenant,
    location: PickupLocation,
    date: date_type,
    slot_start: time_type,
    session_key: str,
) -> None:
    """Geef de hold van deze sessie vrij (bij submit-success of slot-wissel)."""
    key = _make_key(tenant.id, location.id, date, slot_start, session_key)
    cache.delete(key)
    _index_remove(tenant, location, date, slot_start, session_key)


def session_holds(
    tenant: Tenant,
    location: PickupLocation,
    date: date_type,
    slot_start: time_type,
    session_key: str,
) -> bool:
    """Read-only: heeft deze sessie een actieve hold op dit blok?

    Gebruikt door de capaciteit-gate (COMMIT_6) om de eigen hold van de klant niet
    tegen z'n eigen order mee te tellen.
    """
    key = _make_key(tenant.id, location.id, date, slot_start, session_key)
    return cache.get(key) is not None


@serialized_hold
def active_holds_count(
    tenant: Tenant,
    location: PickupLocation,
    date: date_type,
    slot_start: time_type,
) -> int:
    """Tel actieve holds voor dit blok over alle sessies.

    Leest de index-set en telt alleen sessies waarvan de hold-key nog leeft;
    verlopen entries worden opportunistisch uit de index opgeruimd.
    """
    index_key = _index_key(tenant.id, location.id, date, slot_start)
    sessions: set[str] = set(cache.get(index_key) or set())
    alive = 0
    stale: set[str] = set()
    for session_key in sessions:
        member_key = _make_key(tenant.id, location.id, date, slot_start, session_key)
        if cache.get(member_key) is not None:
            alive += 1
        else:
            stale.add(session_key)
    if stale:
        remaining = sessions - stale
        if remaining:
            cache.set(index_key, remaining, timeout=SLOT_HOLD_TTL_SECONDS)
        else:
            cache.delete(index_key)
    return alive

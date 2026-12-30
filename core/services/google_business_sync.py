"""Sync van MadeFlow-openingstijden + sluitingen naar Google Business Profile.

`sync_tenant` is het ene entrypoint dat beide triggers (inline na opslaan +
dagelijkse cron) gebruiken. Het pusht:
- reguliere openingstijden (`PickupLocation.opening_schedule` -> `regularHours`);
- sluitingen (`announcements.services.blocked_dates_for`, 120 dagen -> `specialHours`);
- extra open dagen (`PickupLocation.extra_open_days`, zelfde venster -> open
  `specialHours`). Sluiting wint: een geblokkeerde datum blijft dicht.

Diff-bewust: per locatie wordt een hash van de te pushen data in `credentials`
bewaard (`regular_hours_hash` / `special_hours_hash`), zodat ongewijzigde data
geen PATCH (en geen quota) kost. Fail-closed bij ontbrekend token/mapping (geen
PATCH, `last_error` gezet); per-locatie fouten gelogd (nooit met token), niet
fataal. De inline-triggers zijn bovendien fail-open: een mislukte sync mag het
opslaan van een locatie of mededeling nooit breken.

Tijdelijke Google-storingen (429/5xx, timeout) zijn geen echte fout: de cron
probeert ze met oplopende backoff opnieuw, logt ze als warning (geen Sentry-alarm)
en toont de bakker een geruststellende melding. De hash wordt pas na een geslaagde
PATCH bijgewerkt, dus de volgende run pakt een storing vanzelf op. Inline draait
zonder retries, zodat opslaan nooit blijft hangen.

Geverifieerd Google-format (Business Information API v1, docs 2026): PATCH op de
locatie-resource met `?updateMask=regularHours|specialHours`. `regularHours.periods`
met `openDay`/`closeDay` (enum MONDAY..SUNDAY) + `openTime`/`closeTime` als
TimeOfDay-object `{hours, minutes}`. `specialHours.specialHourPeriods` met
`startDate` ({year, month, day}) + `closed: true` voor een hele dag dicht, of
`startDate`/`endDate` + `openTime`/`closeTime` voor afwijkende open uren.

Zie docs/features/google-business-profile-sync.md.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any, Literal

import requests
from django.utils import timezone

from core.services.google_business_oauth import (
    GOOGLE_BUSINESS_INFO_BASE,
    GoogleBusinessOAuthError,
    get_valid_token,
)

if TYPE_CHECKING:
    from core.models import GoogleBusinessConfig, Tenant
    from orders.models import PickupLocation

logger = logging.getLogger(__name__)

PATCH_TIMEOUT_SECONDS = 15
# Wachttijd tussen hernieuwde pogingen bij een tijdelijke Google-storing. Alleen
# in achtergrond-context (cron); inline blijft eenmalig zodat opslaan niet hangt.
PATCH_RETRY_BACKOFF = (2, 4, 8)
# Statuscodes die Google zelf als "probeer later opnieuw" bedoelt.
TRANSIENT_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
_TRANSIENT_LAST_ERROR = "Google was tijdelijk niet bereikbaar, we proberen het vanzelf opnieuw."
# Bestaande log-events per veld; blijven ongewijzigd zodat Sentry-zoekacties blijven werken.
_PATCH_LOG_EVENT = {
    "regularHours": "google_sync_patch_failed",
    "specialHours": "google_special_patch_failed",
}


class GoogleTransientError(Exception):
    """Google was tijdelijk niet bereikbaar (429/5xx/timeout), ook na de retries."""


_DAY_ENUM = {
    1: "MONDAY",
    2: "TUESDAY",
    3: "WEDNESDAY",
    4: "THURSDAY",
    5: "FRIDAY",
    6: "SATURDAY",
    7: "SUNDAY",
}


# ---------------------------------------------------------------------------
# Payload-conversie
# ---------------------------------------------------------------------------
def _parse_time(value: str) -> tuple[int, int]:
    """'08:30' -> (8, 30). Raise ValueError bij een ongeldig formaat."""
    hours, minutes = value.split(":")
    return int(hours), int(minutes)


def schedule_to_regular_hours(opening_schedule: dict[str, Any]) -> dict[str, Any]:
    """Zet een `opening_schedule` om naar een Google `regularHours`-payload.

    Dichte dagen (`open: false`) en dagen met een ongeldige tijd worden weggelaten.
    """
    periods: list[dict[str, Any]] = []
    for day_num in range(1, 8):
        day = opening_schedule.get(str(day_num), {})
        if not day.get("open"):
            continue
        try:
            open_h, open_m = _parse_time(day["from"])
            close_h, close_m = _parse_time(day["until"])
        except (KeyError, ValueError, AttributeError):
            continue
        periods.append(
            {
                "openDay": _DAY_ENUM[day_num],
                "openTime": {"hours": open_h, "minutes": open_m},
                "closeDay": _DAY_ENUM[day_num],
                "closeTime": {"hours": close_h, "minutes": close_m},
            }
        )
    return {"periods": periods}


def _google_date(d: date) -> dict[str, int]:
    return {"year": d.year, "month": d.month, "day": d.day}


def blocked_dates_to_special_hours(
    blocked: dict[date, str],
    extra_open: dict[date, dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Zet sluitingen en extra open dagen om naar een Google `specialHours`-payload.

    Elke geblokkeerde datum wordt een hele-dag-gesloten period; Google gebruikt de
    reden niet, alleen `closed: true`. Elke extra open dag (`{datum: {"from",
    "until"}}`) wordt een open period op die ene datum. Sluiting wint: een datum die
    geblokkeerd is krijgt geen open period (zelfde regel als de afhaaldatums in
    `orders/services/available_dates.py`). Een extra dag met een ongeldige tijd valt
    weg. Periods staan op datum gesorteerd. Een lege lijst wist bestaande special
    hours.
    """
    by_date: dict[date, dict[str, Any]] = {}
    for d, hours in (extra_open or {}).items():
        try:
            open_h, open_m = _parse_time(hours["from"])
            close_h, close_m = _parse_time(hours["until"])
        except (KeyError, ValueError, AttributeError, TypeError):
            continue
        by_date[d] = {
            "startDate": _google_date(d),
            "openTime": {"hours": open_h, "minutes": open_m},
            "endDate": _google_date(d),
            "closeTime": {"hours": close_h, "minutes": close_m},
        }
    for d in blocked:
        by_date[d] = {"startDate": _google_date(d), "closed": True}  # sluiting wint
    return {"specialHourPeriods": [by_date[d] for d in sorted(by_date)]}


def _extra_open_hours(
    location: PickupLocation, start: date, end: date
) -> dict[date, dict[str, str]]:
    """Extra open dagen van `location` in [start, end] binnen de beschikbaarheidsperiode."""
    extra = location.extra_open_days or {}
    return {d: extra[d.isoformat()] for d in location.extra_days_between(start, end)}


def _hash_payload(payload: dict[str, Any]) -> str:
    """Stabiele hash van een payload voor de diff-bewuste vergelijking."""
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


# ---------------------------------------------------------------------------
# Gedeelde sync-helpers
# ---------------------------------------------------------------------------
def _patch_location(
    token: str,
    location_name: str,
    payload: dict[str, Any],
    update_mask: str,
    *,
    retry: bool = True,
) -> None:
    """PATCH een veld op een Google-locatie-resource (locations/...).

    Waarheids-contract: keert alleen normaal terug als Google de wijziging heeft
    geaccepteerd (2xx). Een tijdelijke storing (429/5xx, timeout, connectiefout)
    wordt met oplopende backoff opnieuw geprobeerd en eindigt als
    `GoogleTransientError`; een echte fout (400/401/403/...) komt als `HTTPError`
    naar buiten. Met `retry=False` blijft het bij één poging (inline-context).
    """
    backoff = PATCH_RETRY_BACKOFF if retry else ()
    for attempt in range(len(backoff) + 1):
        last_attempt = attempt == len(backoff)
        try:
            resp = requests.patch(
                f"{GOOGLE_BUSINESS_INFO_BASE}/{location_name}",
                params={"updateMask": update_mask},
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                },
                json=payload,
                timeout=PATCH_TIMEOUT_SECONDS,
            )
        except (requests.ConnectionError, requests.Timeout) as exc:
            if last_attempt:
                raise GoogleTransientError(type(exc).__name__) from exc
            reason = type(exc).__name__
        else:
            if resp.status_code not in TRANSIENT_STATUS_CODES:
                resp.raise_for_status()
                return
            if last_attempt:
                raise GoogleTransientError(f"HTTP {resp.status_code}")
            reason = f"HTTP {resp.status_code}"
        logger.warning(
            "google_patch_retry",
            extra={"location_name": location_name, "reason": reason, "attempt": attempt + 1},
        )
        time.sleep(backoff[attempt])


def _try_patch(
    config: GoogleBusinessConfig,
    location: PickupLocation,
    payload: dict[str, Any],
    update_mask: str,
    token: str,
    *,
    retry: bool,
) -> Literal["ok", "transient", "failed"]:
    """PATCH een locatie en vertaal het resultaat naar een uitkomst voor de caller.

    Waarheids-contract: "ok" betekent dat Google de wijziging heeft geaccepteerd.
    "transient" = Google lag er even uit (warning, geen Sentry-alarm, volgende run
    probeert vanzelf opnieuw); "failed" = een echte fout die aandacht vraagt.
    """
    try:
        _patch_location(token, location.google_location_name, payload, update_mask, retry=retry)
    except GoogleTransientError as exc:
        logger.warning(
            "google_patch_unavailable",
            extra={
                "tenant": config.tenant_id,
                "location": location.pk,
                "update_mask": update_mask,
                "reason": str(exc),
            },
        )
        return "transient"
    except Exception:
        logger.exception(
            _PATCH_LOG_EVENT[update_mask],
            extra={"tenant": config.tenant_id, "location": location.pk},
        )
        return "failed"
    return "ok"


def _resolve_token(config: GoogleBusinessConfig) -> str | None:
    """Geldig access token, of None bij fail-closed (`last_error` gezet)."""
    try:
        return get_valid_token(config)
    except GoogleBusinessOAuthError as exc:
        config.last_error = str(exc)
        config.save(update_fields=["last_error", "updated_at"])
        logger.warning("google_sync_no_token", extra={"tenant": config.tenant_id})
        return None


def _coupled_locations(
    config: GoogleBusinessConfig, only_location: PickupLocation | None
) -> list[PickupLocation]:
    """De gekoppelde afhaallocaties (of alleen `only_location` indien gekoppeld)."""
    from orders.models import PickupLocation

    if only_location is not None:
        return [only_location] if only_location.google_location_name else []
    return list(PickupLocation.objects.for_tenant(config.tenant).exclude(google_location_name=""))


def _finish(
    config: GoogleBusinessConfig,
    failed: list[str],
    unavailable: list[str],
    pushed_any: bool,
) -> None:
    """Werk `last_sync_at`/`last_error` bij en sla op.

    Een echte fout weegt zwaarder dan een tijdelijke storing: die laatste krijgt een
    geruststellende tekst, want de volgende run pakt hem vanzelf op.
    """
    config.last_sync_at = timezone.now()
    if failed:
        config.last_error = "Synchronisatie mislukt voor: " + ", ".join(failed)
    elif unavailable:
        config.last_error = _TRANSIENT_LAST_ERROR
    elif pushed_any:
        config.last_error = ""
    config.save(update_fields=["credentials", "last_sync_at", "last_error", "updated_at"])


# ---------------------------------------------------------------------------
# Sync-entrypoints
# ---------------------------------------------------------------------------
def sync_regular_hours(
    config: GoogleBusinessConfig,
    only_location: PickupLocation | None = None,
    *,
    retry: bool = True,
) -> None:
    """Push de reguliere openingstijden van gekoppelde locaties naar Google."""
    token = _resolve_token(config)
    if token is None:
        return

    creds = config.credentials or {}
    hashes = creds.get("regular_hours_hash", {})
    if not isinstance(hashes, dict):
        hashes = {}

    failed: list[str] = []
    unavailable: list[str] = []
    pushed_any = False
    for location in _coupled_locations(config, only_location):
        if not location.opening_schedule:
            logger.info(
                "google_sync_skip_no_schedule",
                extra={"tenant": config.tenant_id, "location": location.pk},
            )
            continue
        payload = {"regularHours": schedule_to_regular_hours(location.opening_schedule)}
        digest = _hash_payload(payload)
        if hashes.get(location.google_location_name) == digest:
            continue  # diff-bewust: ongewijzigd
        result = _try_patch(config, location, payload, "regularHours", token, retry=retry)
        if result == "transient":
            unavailable.append(location.name)
            continue
        if result == "failed":
            failed.append(location.name)
            continue
        hashes[location.google_location_name] = digest
        pushed_any = True

    creds["regular_hours_hash"] = hashes
    config.credentials = creds
    _finish(config, failed, unavailable, pushed_any)


def sync_special_hours(
    config: GoogleBusinessConfig,
    only_location: PickupLocation | None = None,
    *,
    retry: bool = True,
) -> None:
    """Push sluitingen + extra open dagen (120 dagen vooruit) van gekoppelde locaties.

    Per locatie levert `blocked_dates_for(tenant, location, ...)` zowel de
    tenant-brede als de locatie-specifieke sluitingen (zie die docstring), zodat
    een locatie-specifieke sluiting nooit op de verkeerde Google-locatie landt.
    De extra open dagen staan op de locatie zelf (`extra_open_days`). Google
    vervangt de hele lijst bij elke PATCH, dus beide moeten in dezelfde payload.
    """
    from announcements.services import MAX_BLOCKED_LOOKAHEAD, blocked_dates_for

    token = _resolve_token(config)
    if token is None:
        return

    today = timezone.localdate()
    window_end = today + timedelta(days=MAX_BLOCKED_LOOKAHEAD)

    creds = config.credentials or {}
    hashes = creds.get("special_hours_hash", {})
    if not isinstance(hashes, dict):
        hashes = {}

    failed: list[str] = []
    unavailable: list[str] = []
    pushed_any = False
    for location in _coupled_locations(config, only_location):
        blocked = blocked_dates_for(config.tenant, location, start=today, end=window_end)
        extra_open = _extra_open_hours(location, today, window_end)
        if not blocked and not extra_open and location.google_location_name not in hashes:
            continue  # nooit special hours gepusht -> niets te wissen, geen PATCH
        payload = {"specialHours": blocked_dates_to_special_hours(blocked, extra_open)}
        digest = _hash_payload(payload)
        if hashes.get(location.google_location_name) == digest:
            continue  # diff-bewust: ongewijzigd
        result = _try_patch(config, location, payload, "specialHours", token, retry=retry)
        if result == "transient":
            unavailable.append(location.name)
            continue
        if result == "failed":
            failed.append(location.name)
            continue
        hashes[location.google_location_name] = digest
        pushed_any = True

    creds["special_hours_hash"] = hashes
    config.credentials = creds
    _finish(config, failed, unavailable, pushed_any)


def sync_tenant(config: GoogleBusinessConfig) -> None:
    """Het ene entrypoint voor beide triggers: reguliere openingstijden + sluitingen."""
    sync_regular_hours(config)
    sync_special_hours(config)


def _active_config(tenant: Tenant) -> GoogleBusinessConfig | None:
    from core.models import GoogleBusinessConfig

    config: GoogleBusinessConfig | None = GoogleBusinessConfig.objects.for_tenant(tenant).first()
    if config is None or not config.is_active:
        return None
    return config


def sync_location_inline(tenant: Tenant, location: PickupLocation) -> None:
    """Fail-open inline-trigger na het opslaan van een locatie.

    Pusht de reguliere uren én de special hours van deze ene locatie, want het
    locatieformulier bewaart ook de extra open dagen. De special-sync is
    diff-bewust, dus zonder wijziging kost hij geen PATCH.
    No-op als de locatie niet gekoppeld is of de tenant geen actieve config heeft.
    Mag nooit een exception naar de view laten ontsnappen. Geen retries: de bakker
    wacht op zijn opslaan-request, de dagelijkse cron haalt een storing wel in.
    """
    if not location.google_location_name:
        return
    config = _active_config(tenant)
    if config is None:
        return
    try:
        sync_regular_hours(config, only_location=location, retry=False)
    except Exception:
        logger.exception("google_inline_sync_failed", extra={"tenant": tenant.pk})
    try:
        sync_special_hours(config, only_location=location, retry=False)
    except Exception:
        logger.exception("google_special_inline_failed", extra={"tenant": tenant.pk})


def sync_special_hours_inline(tenant: Tenant) -> None:
    """Fail-open inline-trigger na het opslaan van een mededeling (sluitingen).

    Een sluiting kan tenant-breed of locatie-specifiek zijn, dus syncen we alle
    gekoppelde locaties. No-op zonder actieve config; nooit een exception naar de
    view. Geen retries, om dezelfde reden als `sync_location_inline`.
    """
    config = _active_config(tenant)
    if config is None:
        return
    try:
        sync_special_hours(config, retry=False)
    except Exception:
        logger.exception("google_special_inline_failed", extra={"tenant": tenant.pk})

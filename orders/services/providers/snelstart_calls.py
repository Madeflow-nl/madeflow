"""Teller van de aanroepen naar SnelStart, per bakkerij per dag.

SnelStart beoordeelt een koppeling bij de certificering op het aantal aanroepen en het
percentage dat misgaat (mail partner@snelstart.nl, 14 jul 2026). Deze teller laat ons dat
zelf eerder zien: de nachtmail noemt fouten, ``snelstart_aanroepen`` toont het verloop.

Een fout is elk antwoord vanaf 400 en elke aanroep zonder antwoord. De tellers staan in de
cache (database-cache, gedeeld door web en cron) en vervallen na 40 dagen. Tellen mag nooit
een aanroep laten mislukken: elke fout in de teller wordt geslikt en gelogd.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Any

from django.core.cache import cache
from django.utils import timezone

logger = logging.getLogger(__name__)

KEEP_SECONDS = 40 * 24 * 3600
_KINDS = ("total", "errors", "rate_limited")


def _key(tenant_id: Any, day: date, kind: str) -> str:
    return f"snelstart_calls:{tenant_id}:{day.isoformat()}:{kind}"


def _bump(key: str) -> None:
    if not cache.add(key, 1, KEEP_SECONDS):
        try:
            cache.incr(key)
        except ValueError:
            cache.set(key, 1, KEEP_SECONDS)


def endpoint_of(method: str, url: str) -> str:
    """ "GET grootboekmutaties": methode plus het eerste padsegment na /v2/ (token: "POST token")."""
    path = url.split("?", 1)[0]
    if "/v2/" not in path:
        return f"{method} {path.rstrip('/').rsplit('/', 1)[-1]}"
    return f"{method} {path.split('/v2/', 1)[1].split('/', 1)[0]}"


def _endpoint_key(tenant_id: Any, day: date, endpoint: str, kind: str) -> str:
    return f"snelstart_calls:{tenant_id}:{day.isoformat()}:ep:{endpoint}:{kind}"


def _remember_endpoint(tenant_id: Any, day: date, endpoint: str) -> None:
    key = _key(tenant_id, day, "endpoints")
    known = list(cache.get(key) or [])
    if endpoint not in known:
        cache.set(key, [*known, endpoint], KEEP_SECONDS)


def record(config: Any, status: int | None, *, limited: bool = False, endpoint: str = "") -> None:
    """Tel één aanroep. ``status`` is de HTTP-status, of None als er geen antwoord kwam.

    ``limited``: het antwoord was een limiet (429, of 403 "Out of call volume quota").
    ``endpoint``: methode plus resource (``endpoint_of``), voor het verslag per endpoint."""
    try:
        tenant_id = getattr(config, "tenant_id", None)
        if tenant_id is None:
            return
        day = timezone.localdate()
        failed = status is None or status >= 400
        _bump(_key(tenant_id, day, "total"))
        if failed:
            _bump(_key(tenant_id, day, "errors"))
        if status == 429 or limited:
            _bump(_key(tenant_id, day, "rate_limited"))
        if endpoint:
            _remember_endpoint(tenant_id, day, endpoint)
            _bump(_endpoint_key(tenant_id, day, endpoint, "total"))
            if failed:
                _bump(_endpoint_key(tenant_id, day, endpoint, "errors"))
    except Exception:
        logger.exception("snelstart_calls_record_failed")


def endpoint_counts(tenant_id: Any, day: date) -> dict[str, dict[str, int]]:
    """Per endpoint de aanroepen en fouten van die dag."""
    return {
        endpoint: {
            kind: int(cache.get(_endpoint_key(tenant_id, day, endpoint, kind)) or 0)
            for kind in ("total", "errors")
        }
        for endpoint in cache.get(_key(tenant_id, day, "endpoints")) or []
    }


def day_counts(tenant_id: Any, day: date) -> dict[str, int]:
    return {kind: int(cache.get(_key(tenant_id, day, kind)) or 0) for kind in _KINDS}


def history(
    tenant_id: Any, days: int, today: date | None = None
) -> list[tuple[date, dict[str, int]]]:
    today = today or timezone.localdate()
    return [
        (today - timedelta(days=n), day_counts(tenant_id, today - timedelta(days=n)))
        for n in range(days - 1, -1, -1)
    ]


def error_line(tenant_id: Any, day: date) -> str:
    """Eén regel voor de nachtmail als er fouten waren; leeg als alles goed ging."""
    counts = day_counts(tenant_id, day)
    if not counts["errors"]:
        return ""
    share = counts["errors"] * 100 / counts["total"] if counts["total"] else 100
    extra = (
        f", waarvan {counts['rate_limited']} wegens te veel aanroepen"
        if counts["rate_limited"]
        else ""
    )
    return (
        f"SnelStart {day.isoformat()}: {counts['total']} aanroepen, {counts['errors']} fout "
        f"({share:.1f}%){extra}."
    )

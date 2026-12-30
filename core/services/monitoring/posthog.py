"""Dode-man-check voor PostHog: stroomt de autocapture nog?

PostHog autocapture vuurt op elke paginaweergave. 24 uur stilte op een live site
betekent dat de browser-pipeline kapot is (bijvoorbeeld een CSP-regressie). Dat is
de kanarie voor de hele browser-observability - ook de Sentry-SDK zit op dezelfde
keten. De check leest het laatste-event-tijdstip via het PostHog query-endpoint
(personal API key, los van de publieke ingest-key) en faalt altijd dicht.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from core.services.monitoring.deadman import (
    STATE_FAILED,
    STATE_NOT_CONFIGURED,
    STATE_OK,
    STATE_SILENT,
    DeadmanCheck,
)

logger = logging.getLogger(__name__)

_SILENCE_HOURS = 24
_TIMEOUT_SECONDS = 8


def check_posthog_alive() -> DeadmanCheck:
    """Vraag het laatste autocapture-event op en bepaal de dode-man-staat.

    States: ``ok`` (<24u) / ``stil`` (>=24u of geen events) / ``faalde`` (API-fout
    of timeout, fail-closed) / ``uit`` (geen personal key gezet = neutrale regel).
    Crasht nooit: bij elke fout een ``faalde``-melding, zodat de digest-opbouw door
    kan.
    """
    from django.conf import settings

    key = getattr(settings, "POSTHOG_PERSONAL_API_KEY", "")
    project = getattr(settings, "POSTHOG_PROJECT_ID", "")
    host = getattr(settings, "POSTHOG_API_HOST", "https://eu.posthog.com")
    if not key or not project:
        return DeadmanCheck("PostHog", STATE_NOT_CONFIGURED, "geen personal API key")

    import json as json_mod
    import urllib.request

    url = f"{host.rstrip('/')}/api/projects/{project}/query/"
    body = json_mod.dumps(
        {"query": {"kind": "HogQLQuery", "query": "SELECT max(timestamp) FROM events"}}
    ).encode()
    req = urllib.request.Request(  # noqa: S310
        url,
        data=body,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT_SECONDS) as resp:  # noqa: S310
            data = json_mod.loads(resp.read())
    except Exception as exc:
        logger.warning("PostHog dode-man-check faalde: %s", exc)
        return DeadmanCheck("PostHog", STATE_FAILED, _error_detail(exc))

    last = _extract_last_timestamp(data)
    # Een leeg project geeft via max(timestamp) een epoch-default (1970) terug i.p.v.
    # None; behandel een implausibel oude waarde als "geen events" (niet als een event
    # van 50+ jaar geleden).
    if last is None or last.year < 2005:
        return DeadmanCheck("PostHog", STATE_SILENT, "geen events gevonden")

    from django.utils import timezone

    age = timezone.now() - last
    if age > timedelta(hours=_SILENCE_HOURS):
        hours = int(age.total_seconds() // 3600)
        return DeadmanCheck("PostHog", STATE_SILENT, f"laatste event {hours}u geleden")
    return DeadmanCheck("PostHog", STATE_OK, "events stromen")


def _extract_last_timestamp(data: object) -> datetime | None:
    """Haal ``max(timestamp)`` uit het query-antwoord ``{"results": [[<ts>]]}``."""
    from django.utils.dateparse import parse_datetime

    try:
        results = data.get("results") if isinstance(data, dict) else None
        raw = results[0][0] if results and results[0] else None
    except (IndexError, TypeError):
        return None
    if not raw:
        return None
    dt = parse_datetime(raw if isinstance(raw, str) else str(raw))
    if dt is None:
        return None
    # PostHog levert UTC; maak naïeve waarden expliciet aware zodat het verschil klopt.
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt


def _error_detail(exc: Exception) -> str:
    """Compacte foutregel; HTTP-code als die er is, anders de string."""
    if hasattr(exc, "code"):
        return f"HTTP {getattr(exc, 'code', '')}: {getattr(exc, 'reason', '')}"
    return str(exc)

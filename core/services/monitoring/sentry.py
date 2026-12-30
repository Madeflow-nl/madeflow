"""Sentry-integratie: opgehaalde unresolved issues voor het admin-dashboard."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.services.monitoring.deadman import DeadmanCheck

logger = logging.getLogger(__name__)


def get_sentry_issues() -> dict[str, object]:
    """Fetch unresolved Sentry issues via API, cached for 5 minutes.

    Returns dict with keys: configured, issues, total, error.
    """
    from django.conf import settings

    token = getattr(settings, "SENTRY_API_TOKEN", "")
    org = getattr(settings, "SENTRY_ORG", "")
    project = getattr(settings, "SENTRY_PROJECT", "")

    if not all([token, org, project]):
        return {"configured": False, "issues": [], "total": 0, "error": ""}

    # Try cache first
    from django.core.cache import cache

    cache_key = "platform_admin:sentry_issues"
    cached: dict[str, object] | None = cache.get(cache_key)
    if cached is not None:
        return cached

    import json as json_mod
    import urllib.request

    url = (
        f"https://sentry.io/api/0/projects/{org}/{project}/issues/"
        f"?query=is:unresolved&sort=freq&limit=15"
    )
    req = urllib.request.Request(  # noqa: S310
        url,
        headers={
            "Authorization": f"Bearer {token}",
        },
    )

    try:
        with urllib.request.urlopen(req, timeout=10) as resp:  # noqa: S310
            data = json_mod.loads(resp.read())
    except Exception as exc:
        logger.exception("Sentry API call failed")
        error_detail = str(exc)
        if hasattr(exc, "code"):
            error_detail = f"HTTP {getattr(exc, 'code', '')}: {getattr(exc, 'reason', '')}"
        result: dict[str, object] = {
            "configured": True,
            "issues": [],
            "total": 0,
            "error": f"Sentry API: {error_detail}",
        }
        cache.set(cache_key, result, 60)  # cache error 1 min
        return result

    issues = []
    for item in data:
        issues.append(
            {
                "id": item.get("id"),
                "title": item.get("title", ""),
                "culprit": item.get("culprit", ""),
                "level": item.get("level", "error"),
                "count": int(item.get("count", 0)),
                "first_seen": item.get("firstSeen", ""),
                "last_seen": item.get("lastSeen", ""),
                "permalink": item.get("permalink", ""),
            }
        )

    total_unresolved = sum(i["count"] for i in issues)

    result = {
        "configured": True,
        "issues": issues,
        "total": total_unresolved,
        "error": "",
    }
    cache.set(cache_key, result, 300)  # 5 min cache
    return result


def check_sentry_alive() -> DeadmanCheck:
    """Dode-man-check voor Sentry: is de error-API bereikbaar en geconfigureerd?

    Sentry is errors-only, dus "geen events 24u" is geen signaal (een rustige dag =
    geen fouten = goed). De zinvolle dode-man is of we de API kunnen bereiken: zo niet,
    dan zien we echte fouten ook niet. We alarmeren dus op ``faalde``, niet op stilte.
    De browser-SDK-kant (CSP-breuk) wordt door de PostHog-kanarie gedekt, niet hier.

    States: ``ok`` (API bereikbaar) / ``faalde`` (API-fout) / ``uit`` (geen token).
    Hergebruikt ``get_sentry_issues`` (incl. caching), maakt geen eigen API-call.
    """
    from core.services.monitoring.deadman import (
        STATE_FAILED,
        STATE_NOT_CONFIGURED,
        STATE_OK,
        DeadmanCheck,
    )

    result = get_sentry_issues()
    if not result.get("configured"):
        return DeadmanCheck("Sentry", STATE_NOT_CONFIGURED, "geen API-token")
    error = result.get("error")
    if error:
        return DeadmanCheck("Sentry", STATE_FAILED, str(error))
    return DeadmanCheck("Sentry", STATE_OK, "API bereikbaar")


def get_tenant_sentry_issues(
    tenant_slug: str, *, hours: int = 48, limit: int = 5
) -> list[dict[str, object]]:
    """Unresolved Sentry-issues van één tenant (tenant-tag), laatste ``hours`` uur.

    Voor het support-snapshot. **Fail-open**: bij ontbrekende config/token of een
    API-fout een lege lijst - de support-mail mag nooit blokkeren op Sentry. Geen
    cache: support-vragen zijn zeldzaam, verse data is beter. Filtert server-side op
    de ``tenant``-tag (gezet in core/request_id.py), dus geen lek tussen tenants.
    """
    from django.conf import settings

    token = getattr(settings, "SENTRY_API_TOKEN", "")
    org = getattr(settings, "SENTRY_ORG", "")
    project = getattr(settings, "SENTRY_PROJECT", "")
    if not all([token, org, project, tenant_slug]):
        return []

    import json as json_mod
    import urllib.parse
    import urllib.request

    query = f"is:unresolved tenant:{tenant_slug} lastSeen:-{hours}h"
    url = (
        f"https://sentry.io/api/0/projects/{org}/{project}/issues/"
        f"?query={urllib.parse.quote(query)}&sort=freq&limit={limit}"
    )
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})  # noqa: S310

    try:
        with urllib.request.urlopen(req, timeout=10) as resp:  # noqa: S310
            data = json_mod.loads(resp.read())
    except Exception:
        logger.warning("Sentry tenant-issues call faalde voor tenant %s", tenant_slug)
        return []

    if not isinstance(data, list):
        return []
    return [
        {
            "title": item.get("title", ""),
            "count": int(item.get("count", 0)),
            "last_seen": item.get("lastSeen", ""),
            "permalink": item.get("permalink", ""),
        }
        for item in data[:limit]
    ]

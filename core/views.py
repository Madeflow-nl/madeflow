"""Core views: health checks, diagnostics en Google Place search.

SettingsView en log_support_click zijn verplaatst naar core/views_settings.py
in Tier 2.1 (2026-04-09). Zie docs/plans/PLAN_FORMS_MIGRATION.md Commit 0.1.
"""

from __future__ import annotations

import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import requests as http_requests
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.db import connections
from django.http import HttpRequest, HttpResponse, HttpResponseNotFound, JsonResponse
from django.utils.translation import gettext
from django.views import View

from core.logging import get_logger
from core.mixins import BackofficeLoginRequiredMixin, RoleRequiredMixin
from core.models import TenantStaff


def _git_meta() -> dict[str, str]:
    """
    Best-effort git metadata from the checked-out codebase.

    We keep this super lightweight and defensive:
    - Only used for diagnostics (superuser-only).
    - Never raises; returns empty strings on failure.
    """
    base_dir = getattr(settings, "BASE_DIR", None)
    if not base_dir:
        return {"git_commit": "", "git_tag": ""}

    repo = str(base_dir)

    def _run(args: list[str]) -> str:
        return subprocess.run(  # noqa: S603 – args are hardcoded git commands, not user input
            args,
            capture_output=True,
            text=True,
            timeout=0.2,
            check=True,
        ).stdout.strip()

    commit = ""
    tag = ""
    try:
        commit = _run(["git", "-C", repo, "rev-parse", "--short", "HEAD"])
    except Exception:
        commit = ""

    try:
        tag = _run(["git", "-C", repo, "describe", "--tags", "--abbrev=0"])
    except Exception:
        tag = ""

    return {"git_commit": commit, "git_tag": tag}


def healthz(request: HttpRequest) -> JsonResponse:
    """
    Lightweight health endpoint for deploy checks.

    Returns JSON with status and optional release id. Includes a cheap DB check.
    Geeft HTTP 503 als de DB-check faalt (anders 200), zodat de deploy-healthcheck
    (``curl -sf``) en een uptime-monitor een degraded database opmerken; een kale
    HTTP-monitor ziet een 200-met-``db_ok:false`` anders niet.
    """
    # Release ID resolution order (deterministic; works without .git in container):
    # 1) ENV RELEASE_ID (explicit override)
    # 2) ENV GIT_DESCRIBE (baked into image at build time)
    # 3) ENV GIT_SHA (baked into image at build time)
    # 4) "unknown"
    release_id = (
        os.getenv("RELEASE_ID") or os.getenv("GIT_DESCRIBE") or os.getenv("GIT_SHA") or "unknown"
    )
    db_ok = True
    try:
        with connections["default"].cursor() as cursor:
            cursor.execute("SELECT 1;")
            cursor.fetchone()
    except Exception:
        db_ok = False

    payload = {
        "status": "ok" if db_ok else "degraded",
        "release_id": release_id,
        "db_ok": db_ok,
    }
    return JsonResponse(payload, status=200 if db_ok else 503)


@login_required(login_url="/login/")
def diagnostics(request: HttpRequest) -> HttpResponse:
    """
    Superuser-only diagnostics endpoint.

    Guardrails:
    - No customer/order PII.
    - For everyone else: 404 with empty body (no redirect, no hints).
    """
    if not (request.user.is_authenticated and request.user.is_superuser):
        return HttpResponseNotFound()

    release_id = getattr(settings, "RELEASE_ID", "") or ""
    git_meta = _git_meta()

    db_ok = True
    try:
        with connections["default"].cursor() as cursor:
            cursor.execute("SELECT 1;")
            cursor.fetchone()
    except Exception:
        db_ok = False

    backup_dir = Path(getattr(settings, "BACKUP_DIR", "/srv/backups/madeflow/postgres"))
    last_backup = None
    try:
        dumps = sorted(
            backup_dir.glob("pgdump_*.dump"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if dumps:
            p = dumps[0]
            last_backup = {
                "dump_file": p.name,
                "dump_mtime_utc": datetime.fromtimestamp(p.stat().st_mtime, tz=UTC).isoformat(),
            }
    except Exception:
        last_backup = None

    payload = {
        "db_ok": db_ok,
        "release_id": release_id,
        "last_backup": last_backup,
        "git_tag": git_meta["git_tag"],
        "git_commit": git_meta["git_commit"],
    }
    return JsonResponse(payload)


class GooglePlaceSearchView(BackofficeLoginRequiredMixin, RoleRequiredMixin, View):
    required_role = TenantStaff.ROLE_OWNER

    """AJAX endpoint: search Google Places by query string."""

    def get(self, request: HttpRequest) -> JsonResponse:
        query = request.GET.get("q", "").strip()
        if not query:
            return JsonResponse({"results": []})

        api_key = getattr(settings, "GOOGLE_PLACES_API_KEY", "")
        if not api_key:
            return JsonResponse(
                {
                    "results": [],
                    "error": "google_places_not_configured",
                    "message": gettext(
                        "Google koppeling is niet actief. Neem contact op met MadeFlow."
                    ),
                }
            )

        try:
            response = http_requests.post(
                "https://places.googleapis.com/v1/places:searchText",
                headers={
                    "Content-Type": "application/json",
                    "X-Goog-Api-Key": api_key,
                    "X-Goog-FieldMask": (
                        "places.id,places.displayName,places.formattedAddress,"
                        "places.rating,places.userRatingCount"
                    ),
                },
                json={"textQuery": query, "maxResultCount": 5},
                timeout=10,
            )
            response.raise_for_status()
        except http_requests.RequestException:
            get_logger(__name__).error("google_places_api_failed", exc_info=True)
            return JsonResponse(
                {
                    "results": [],
                    "error": "google_places_api_error",
                    "message": gettext(
                        "Google kon niet bereikt worden. Probeer het later opnieuw."
                    ),
                }
            )

        results = []
        for place in response.json().get("places", []):
            display_name = place.get("displayName", {})
            results.append(
                {
                    "place_id": place.get("id", ""),
                    "name": display_name.get("text", ""),
                    "address": place.get("formattedAddress", ""),
                    "rating": place.get("rating"),
                    "review_count": place.get("userRatingCount"),
                }
            )

        return JsonResponse({"results": results})

"""Audit trail service voor het loggen van backoffice acties."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any

from core.logging import get_logger
from core.models import ActivityLog

if TYPE_CHECKING:
    from django.contrib.auth.base_user import AbstractBaseUser
    from django.contrib.auth.models import AnonymousUser
    from django.http import HttpRequest

    from core.models import Tenant

logger = get_logger(__name__)


def _get_client_ip(request: HttpRequest) -> str | None:
    """Haal het client IP uit de request (Cloudflare-aware)."""
    # Cloudflare zet het echte IP in CF-Connecting-IP
    ip = request.META.get("HTTP_CF_CONNECTING_IP")
    if not ip:
        ip = request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")[0].strip()
    if not ip:
        ip = request.META.get("REMOTE_ADDR")
    return ip or None


_STIL: ContextVar[bool] = ContextVar("audit_stil", default=False)


@contextmanager
def geen_audit() -> Iterator[None]:
    """Binnen dit blok legt ``log_activity`` niets vast en logt niets.

    Voor een voorbeeld dat de echte opslag draait in een transactie die daarna wordt
    teruggedraaid (ADR-0027, rekenblad-voorbeeld): de database-regel verdwijnt dan wel, maar de
    logregel ``activity_logged`` zou een wijziging melden die nooit plaatsvond.
    """
    token = _STIL.set(True)
    try:
        yield
    finally:
        _STIL.reset(token)


def log_activity(
    *,
    tenant: Tenant,
    actor: AbstractBaseUser | AnonymousUser | None,
    action: str,
    target_type: str,
    target_id: int | None = None,
    target_label: str = "",
    changes: dict[str, Any] | None = None,
    request: HttpRequest | None = None,
) -> ActivityLog:
    """Registreer een actie in de audit trail.

    Args:
        tenant: De tenant waarbinnen de actie plaatsvindt.
        actor: De user die de actie uitvoert (None voor systeem-acties).
        action: Actie-type (bijv. "settings_updated").
        target_type: Model-type (bijv. "customer").
        target_id: PK van het doel-object.
        target_label: Leesbare naam (bijv. "Jan de Vries").
        changes: Delta dict (bijv. {"name": {"old": "Jan", "new": "Johannes"}}).
        request: HttpRequest voor IP-adres extractie.

    Returns:
        Het aangemaakte ActivityLog record.
    """
    ip_address = _get_client_ip(request) if request else None

    if _STIL.get():
        # Een voorbeeld (geen echte wijziging): niets vastleggen en niets loggen.
        return ActivityLog(
            tenant=tenant, action=action, target_type=target_type, target_id=target_id
        )

    entry = ActivityLog.objects.create(
        tenant=tenant,
        actor=actor,  # type: ignore[misc]
        action=action,
        target_type=target_type,
        target_id=target_id,
        target_label=target_label,
        changes=changes or {},
        ip_address=ip_address,
    )

    logger.info(
        "activity_logged",
        action=action,
        target_type=target_type,
        target_id=target_id,
        actor=getattr(actor, "username", None) if actor else None,
    )

    return entry


def build_changes(old: dict[str, Any], new: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Vergelijk twee dicts en retourneer alleen gewijzigde velden.

    Args:
        old: Oude waarden.
        new: Nieuwe waarden.

    Returns:
        Dict met alleen gewijzigde velden: {"veld": {"old": x, "new": y}}.
    """
    changes: dict[str, dict[str, Any]] = {}
    for key in new:
        old_val = old.get(key)
        new_val = new[key]
        # Converteer Decimals etc. naar strings voor JSON serialisatie
        old_str = str(old_val) if old_val is not None else None
        new_str = str(new_val) if new_val is not None else None
        if old_str != new_str:
            changes[key] = {"old": old_str, "new": new_str}
    return changes

"""Talenpakket atomair en controleerbaar vrijgeven of intrekken (COMMIT_95).

Standaard droog: alleen het readiness-rapport en de checksum van het bewijsmanifest. Echt
vrijgeven vraagt een actieve superuser, de releaseversie en precies die checksum. Onder een
lock op de tenant worden manifest en readiness opnieuw gecontroleerd; pas dan gaat het
pakket in één schrijfactie van NL naar NL/EN/DE/FR (nooit EN-only), met audit. Intrekken
stopt alleen nieuwe taalkeuzes: catalogi, vertalingen en vastgelegde orders, documenten
en mails blijven bestaan en renderen in hun eigen taal. Zie docs/features/meertaligheid.md.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from django.db import transaction

from core.language_policy import LANGUAGE_PACK_ALL, LANGUAGE_PACK_NL
from core.models import Tenant
from core.services.activity_log import log_activity
from core.services.language_readiness import ReadinessReport, check_language_readiness


class LanguageReleaseError(ValueError):
    """Vrijgave geweigerd; `code` is stabiel, er is niets geschreven."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class ReleaseResult:
    applied: bool
    checksum: str
    language_pack: str
    report: ReadinessReport | None = None


def evidence_checksum(evidence_path: Path) -> str:
    """SHA-256 van precies dit manifestbestand; ontbrekend geeft een lege checksum."""
    try:
        return hashlib.sha256(evidence_path.read_bytes()).hexdigest()
    except OSError:
        return ""


def _load(evidence_path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(evidence_path.read_bytes().decode("utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _require_platform_actor(actor: Any) -> None:
    if not (actor is not None and actor.is_active and actor.is_superuser):
        raise LanguageReleaseError("actor_not_allowed")


def _report(tenant: Tenant, release_version: str, evidence_path: Path, **check: Any) -> Any:
    return check_language_readiness(
        tenant=tenant,
        release_version=release_version,
        evidence=_load(evidence_path),
        **check,
    )


def release_language_pack(
    *,
    tenant: Tenant,
    actor: Any,
    release_version: str,
    evidence_path: Path,
    dekking: Path,
    catalog_check: Callable[[], object],
    checksum: str = "",
    apply: bool = False,
) -> ReleaseResult:
    """Droog rapport, of (met `apply`) atomair vrijgeven na hercontrole onder lock.

    Waarheids-contract: zonder `apply` wordt niets geschreven. Met `apply` alleen als de
    checksum bij het actuele manifest hoort en de readiness onder de lock nul gaten heeft;
    anders `LanguageReleaseError` en blijft het pakket NL.
    """
    _require_platform_actor(actor)
    check = {"dekking": dekking, "catalog_check": catalog_check}
    current = evidence_checksum(evidence_path)
    if not apply:
        report = _report(tenant, release_version, evidence_path, **check)
        return ReleaseResult(False, current, tenant.language_pack, report)
    if not checksum or checksum != current:
        raise LanguageReleaseError("checksum_mismatch")
    with transaction.atomic():
        locked = Tenant.objects.select_for_update().get(pk=tenant.pk)
        if evidence_checksum(evidence_path) != checksum:
            raise LanguageReleaseError("evidence_changed")
        report = _report(locked, release_version, evidence_path, **check)
        if not report.ready:
            raise LanguageReleaseError("not_ready")
        if locked.language_pack == LANGUAGE_PACK_ALL:
            return ReleaseResult(False, checksum, LANGUAGE_PACK_ALL, report)
        Tenant.objects.filter(pk=locked.pk).update(language_pack=LANGUAGE_PACK_ALL)
        log_activity(
            tenant=locked,
            actor=actor,
            action="talenpakket_vrijgegeven",
            target_type="tenant",
            target_id=locked.pk,
            target_label=locked.slug,
            changes={
                "language_pack": {"old": locked.language_pack, "new": LANGUAGE_PACK_ALL},
                "release_version": release_version,
                "evidence_checksum": checksum,
            },
        )
        transaction.on_commit(_invalidate_tenant_cache)
    return ReleaseResult(True, checksum, LANGUAGE_PACK_ALL, report)


def withdraw_language_pack(*, tenant: Tenant, actor: Any, reason: str) -> bool:
    """Terug naar NL: stopt nieuwe keuzes, laat alle vastgelegde taal en inhoud staan."""
    _require_platform_actor(actor)
    if not reason.strip():
        raise LanguageReleaseError("reason_missing")
    with transaction.atomic():
        locked = Tenant.objects.select_for_update().get(pk=tenant.pk)
        if locked.language_pack == LANGUAGE_PACK_NL:
            return False
        Tenant.objects.filter(pk=locked.pk).update(language_pack=LANGUAGE_PACK_NL)
        log_activity(
            tenant=locked,
            actor=actor,
            action="talenpakket_ingetrokken",
            target_type="tenant",
            target_id=locked.pk,
            target_label=locked.slug,
            changes={
                "language_pack": {"old": locked.language_pack, "new": LANGUAGE_PACK_NL},
                "reason": reason.strip()[:200],
            },
        )
        transaction.on_commit(_invalidate_tenant_cache)
    return True


def _invalidate_tenant_cache() -> None:
    from core.middleware import TenantRoutingMiddleware

    TenantRoutingMiddleware.invalidate_cache()

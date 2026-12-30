"""Credentiallevenscyclus voor het fysieke oven-productiescherm.

De module is de enige plek die ruwe oven-screencredentials genereert of hasht.
Een credential wordt eenmaal teruggegeven bij uitgifte; database en auditlog
bevatten uitsluitend veilige metadata.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, TypeGuard

from django.db import transaction
from django.utils import timezone

from core.services.activity_log import log_activity
from production.models import OvenScreenDevice

if TYPE_CHECKING:
    from django.contrib.auth.base_user import AbstractBaseUser
    from django.http import HttpRequest

    from core.models import Tenant

_SECRET_BYTES = 32
_SECRET_PREFIX = "ovs_"
_SECRET_PATTERN = re.compile(r"^ovs_[A-Za-z0-9_-]{43}$")


@dataclass(frozen=True, slots=True)
class IssuedOvenScreenCredential:
    """Eenmalig resultaat van credentialuitgifte.

    ``raw_secret`` is nodig voor de directe overdracht aan het apparaat, maar
    wordt bewust niet opgenomen in ``repr`` of ``str``.
    """

    device: OvenScreenDevice
    raw_secret: str = field(repr=False)


def hash_oven_screen_secret(raw_secret: str) -> str:
    """Maak de vaste SHA-256-databasewaarde voor een ruw devicecredential."""
    return hashlib.sha256(raw_secret.encode("utf-8")).hexdigest()


def is_well_formed_oven_screen_secret(raw_secret: object) -> TypeGuard[str]:
    """Accepteer uitsluitend het exacte schema dat de issuer genereert."""
    return isinstance(raw_secret, str) and _SECRET_PATTERN.fullmatch(raw_secret) is not None


@transaction.atomic
def issue_oven_screen_credential(
    *,
    tenant: Tenant,
    label: str,
    actor: AbstractBaseUser | None = None,
    request: HttpRequest | None = None,
) -> IssuedOvenScreenCredential:
    """Maak een device en geef het ruwe secret precies in dit resultaat terug."""
    normalized_label = label.strip()
    if not normalized_label:
        raise ValueError("Een oven-screenlabel is verplicht.")
    if not tenant.oven_screen_enabled:
        raise ValueError(
            "De ovenscherm-koppeling staat uit voor deze bakkerij; zet "
            "'oven_screen_enabled' aan (beheer, Lokale apparaten) en probeer opnieuw."
        )

    raw_secret = f"{_SECRET_PREFIX}{secrets.token_urlsafe(_SECRET_BYTES)}"
    device = OvenScreenDevice.objects.create(
        tenant=tenant,
        label=normalized_label,
        token_hash=hash_oven_screen_secret(raw_secret),
    )
    log_activity(
        tenant=tenant,
        actor=actor,
        action="oven_screen_device_created",
        target_type="oven_screen_device",
        target_id=device.pk,
        target_label=device.label,
        request=request,
    )
    return IssuedOvenScreenCredential(device=device, raw_secret=raw_secret)


def get_active_oven_screen_device(
    *,
    tenant: Tenant | None,
    raw_secret: object,
) -> OvenScreenDevice | None:
    """Vind een actief device binnen de vooraf bepaalde tenant, anders ``None``.

    Staat ``oven_screen_enabled`` uit, dan bestaat de koppeling niet: ook een geldig,
    niet-ingetrokken credential geeft ``None``, zonder databasequery.
    """
    if tenant is None or not tenant.oven_screen_enabled:
        return None
    if not is_well_formed_oven_screen_secret(raw_secret):
        return None

    device: OvenScreenDevice | None = (
        OvenScreenDevice.objects.for_tenant(tenant)
        .filter(
            token_hash=hash_oven_screen_secret(raw_secret),
            revoked_at__isnull=True,
        )
        .first()
    )
    return device


def revoke_oven_screen_credential(
    *,
    tenant: Tenant | None,
    device_id: int,
    actor: AbstractBaseUser | None = None,
    request: HttpRequest | None = None,
) -> bool:
    """Trek exact één actief device binnen ``tenant`` in; faal anders gesloten."""
    if tenant is None:
        return False
    return _revoke_oven_screen_credential(
        tenant=tenant,
        device_id=device_id,
        actor=actor,
        request=request,
    )


@transaction.atomic
def _revoke_oven_screen_credential(
    *,
    tenant: Tenant,
    device_id: int,
    actor: AbstractBaseUser | None,
    request: HttpRequest | None,
) -> bool:
    """Voer lookup, intrekking en audit atomisch uit na tenantvalidatie."""

    device = (
        OvenScreenDevice.objects.for_tenant(tenant)
        .filter(pk=device_id, revoked_at__isnull=True)
        .first()
    )
    if device is None:
        return False

    device.revoked_at = timezone.now()
    device.save(update_fields=["revoked_at"])
    log_activity(
        tenant=tenant,
        actor=actor,
        action="oven_screen_device_revoked",
        target_type="oven_screen_device",
        target_id=device.pk,
        target_label=device.label,
        request=request,
    )
    return True

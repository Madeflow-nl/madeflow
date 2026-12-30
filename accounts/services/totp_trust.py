"""TOTP trusted-device: signed cookie zodat een vertrouwd apparaat de verify-stap overslaat.

De cookie is een ``django.core.signing``-token (eigen salt) met de user-id, tenant,
scope en de pk van het bevestigde TOTP-device, met een max-age van 30 dagen.
Fail-closed: ontbrekend, gemanipuleerd, verlopen, een uid-mismatch of een device dat
niet meer bestaat → niet vertrouwd. Een 2FA-reset verwijdert het device, dus elk
oud cookie valt daarmee af (BakteamROOD okt 2026, B5). De salt kwam er tegelijk bij:
v3 bindt tevens aan wachtwoord, globale intrekking en de rechten bij deze bakkerij.
Oude cookies vragen opnieuw een code. Bij uitgifte vanuit een view blijft de fingerprint
gebonden aan de sessiesnapshot, zodat een late response geen intrekking kan vernieuwen.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.contrib.auth.models import User
from django.core import signing
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from accounts.models import UserSecurityState
from accounts.services.session_security import membership_snapshot

if TYPE_CHECKING:
    from django.http import HttpRequest

_SCOPE = "totp_trust"
_SALT = "accounts.totp_trust.v3"


def _confirmed_device_ids(user: User) -> set[int]:
    from django_otp.plugins.otp_totp.models import TOTPDevice

    return set(TOTPDevice.objects.filter(user=user, confirmed=True).values_list("pk", flat=True))


def _security_fingerprint(
    user: User, tenant_id: int, snapshot: dict[str, Any] | None = None
) -> str | None:
    if snapshot is None:
        generation = (
            UserSecurityState.objects.filter(user_id=user.pk)
            .values_list("generation", flat=True)
            .first()
        )
        if generation is None:
            return None
        snapshot = {
            "generation": str(generation),
            "memberships": membership_snapshot(user, tenant_id),
        }
    generation = snapshot.get("generation")
    memberships = snapshot.get("memberships")
    if not isinstance(generation, str) or not isinstance(memberships, dict):
        return None
    key = str(tenant_id)
    if not all(isinstance(memberships.get(kind), dict) for kind in ("staff", "customer")):
        return None
    context = [
        user.get_session_auth_hash(),
        generation,
        user.is_superuser,
        (
            None
            if user.is_superuser
            else {kind: memberships[kind].get(key) for kind in ("staff", "customer")}
        ),
    ]
    return salted_hmac(
        "accounts.totp_trust.security", json.dumps(context, sort_keys=True)
    ).hexdigest()


def make_trust_token(
    user: User, tenant_id: int, *, session_snapshot: dict[str, Any] | None = None
) -> str:
    """Signed token voor 'dit apparaat is vertrouwd voor user binnen deze tenant'.

    Bevat een expliciete ``iat`` (issued-at, epoch) zodat de renewal-nudge de
    resterende vertrouwens-tijd kan berekenen. ``device_is_trusted`` leest ``iat``
    niet. ``did`` is het bevestigde TOTP-device waarmee net is ingelogd.
    """
    device_ids = _confirmed_device_ids(user)
    return signing.dumps(
        {
            "uid": user.pk,
            "tid": tenant_id,
            "did": min(device_ids) if device_ids else None,
            "scope": _SCOPE,
            "security": _security_fingerprint(user, tenant_id, session_snapshot),
            "iat": int(timezone.now().timestamp()),
        },
        salt=_SALT,
    )


def device_is_trusted(request: HttpRequest, user: User) -> bool:
    """Of het huidige apparaat een geldige, niet-verlopen trust-cookie voor ``user`` heeft.

    Fail-closed: geen cookie / verkeerde signature of salt / verlopen / verkeerde
    scope, uid of tenant / device niet (meer) bevestigd → ``False``. De tenant-binding
    voorkomt dat een token van de ene tenant op de andere geldt (naast de
    host-cookie-isolatie als tweede laag); de device-binding laat een 2FA-reset elk
    vertrouwd apparaat intrekken.
    """
    token = request.COOKIES.get(settings.TOTP_TRUST_COOKIE)
    if not token:
        return False
    try:
        data = signing.loads(token, max_age=settings.TOTP_TRUST_MAX_AGE, salt=_SALT)
    except signing.BadSignature:
        return False
    tenant = getattr(request, "tenant", None)
    tenant_id = getattr(tenant, "pk", None)
    if not (
        isinstance(data, dict)
        and data.get("scope") == _SCOPE
        and data.get("uid") == user.pk
        and tenant_id is not None
        and data.get("tid") == tenant_id
    ):
        return False
    current = User.objects.filter(pk=user.pk, is_active=True).first()
    if current is None:
        return False
    fingerprint = _security_fingerprint(current, tenant_id)
    recorded = data.get("security")
    if (
        not isinstance(recorded, str)
        or fingerprint is None
        or not constant_time_compare(recorded, fingerprint)
    ):
        return False
    device_id = data.get("did")
    return isinstance(device_id, int) and device_id in _confirmed_device_ids(current)


def trust_seconds_remaining(request: HttpRequest, user: User) -> int | None:
    """Seconden tot het vertrouwde apparaat verloopt, of ``None`` als onbekend.

    ``None`` bij: geen/ongeldige/verlopen cookie, of een ouder token zonder ``iat``
    (dan valt de nudge terug op 'niets tonen', want zonder ``iat`` is de timing niet
    te bepalen). Gebruikt ``timezone.now()`` zodat de renewal-nudge-tests met
    ``FrozenTimeMixin`` deterministisch zijn (ADR-0009).
    """
    token = request.COOKIES.get(settings.TOTP_TRUST_COOKIE)
    if not token:
        return None
    try:
        data = signing.loads(token, max_age=settings.TOTP_TRUST_MAX_AGE, salt=_SALT)
    except signing.BadSignature:
        return None
    iat = data.get("iat")
    if iat is None:
        return None
    elapsed = int(timezone.now().timestamp()) - int(iat)
    return max(0, settings.TOTP_TRUST_MAX_AGE - elapsed)

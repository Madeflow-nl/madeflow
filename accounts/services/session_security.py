"""Versies van sessierechten, onafhankelijk van Django's wachtwoordhashcontrole."""

from __future__ import annotations

from uuid import uuid4

from django.contrib.auth import HASH_SESSION_KEY, logout
from django.contrib.auth.models import AnonymousUser, User
from django.db import transaction
from django.http import HttpRequest
from django_otp import DEVICE_ID_SESSION_KEY

from accounts.models import CustomerAccount, UserSecurityState
from core.models import TenantStaff

SNAPSHOT_KEY = "_auth_security_snapshot"
KASSA_BINDING_KEY = "_kassa_device_binding"
# Gezet door de pincode-ontgrendeling op een vertrouwd kassa-toestel. Alleen zo'n
# sessie is vrijgesteld van de TOTP-gate op de kassa-host (ISO-2).
KASSA_PIN_SESSION_KEY = "_kassa_pin_unlock"


def forget_request_user(request: HttpRequest) -> None:
    """Verwijder ook reeds ingevulde sync-/async-authcaches van deze request."""
    # audit: geen gebruikersactie - alleen dezelfde authenticatiegrens consequent toepassen.
    user = AnonymousUser()
    request.user = user
    request._cached_user = user  # type: ignore[attr-defined]
    request._acached_user = user  # type: ignore[attr-defined]


def revoke_user_sessions(user: User) -> None:
    """Trek globaal in; alleen callers met bestaande doeluser-autorisatie gebruiken dit."""
    # audit: geen gebruikersactie - beveiligingsboekhouding bij de bestaande deactivatie/reset.
    with transaction.atomic():
        User.objects.select_for_update().only("pk").get(pk=user.pk)
        UserSecurityState.objects.update_or_create(
            user_id=user.pk, defaults={"generation": uuid4()}
        )


def stamp_authenticated_session(
    request: HttpRequest, user: User, *, preserve_scope: bool = False
) -> None:
    """Leg alleen bij bewezen login de generatie vast; hergebruik geen sleutel of OTP."""
    # audit: geen gebruikersactie - login-signaal, geen nieuwe authenticatie-ingang.
    with transaction.atomic():
        current = User.objects.select_for_update().get(pk=user.pk)
        if (
            not current.is_active
            or request.session.get(HASH_SESSION_KEY) != current.get_session_auth_hash()
        ):
            logout(request)
            forget_request_user(request)
            return
        state, _ = UserSecurityState.objects.get_or_create(user_id=current.pk)
        request.session.cycle_key()
        request.session.pop(DEVICE_ID_SESSION_KEY, None)
        if not preserve_scope:
            request.session.pop(KASSA_BINDING_KEY, None)
            request.session.pop(KASSA_PIN_SESSION_KEY, None)
        user.otp_device = None  # type: ignore[attr-defined]
        request.user = user
        request._cached_user = user  # type: ignore[attr-defined]
        request._acached_user = user  # type: ignore[attr-defined]
        request.session[SNAPSHOT_KEY] = {
            "version": 1,
            "uid": current.pk,
            "generation": str(state.generation),
            # Herstel bewijst alleen de tweede factor van de bestaande scope.
            "memberships": (
                request.session[SNAPSHOT_KEY]["memberships"]
                if preserve_scope
                else membership_snapshot(current)
            ),
        }


def session_is_current(request: HttpRequest, user: User) -> bool:
    """Ontbrekende, corrupte of ingetrokken snapshot is nooit een verse login."""
    snapshot = request.session.get(SNAPSHOT_KEY)
    if not isinstance(snapshot, dict):
        return False
    if snapshot.get("version") != 1 or snapshot.get("uid") != user.pk:
        return False
    generation = (
        UserSecurityState.objects.filter(user_id=user.pk)
        .values_list("generation", flat=True)
        .first()
    )
    return generation is not None and snapshot.get("generation") == str(generation)


def membership_snapshot(
    user: User, tenant_id: int | None = None
) -> dict[str, dict[str, dict[str, int | str]]]:
    """Actieve rechten, altijd op user en optioneel de actuele tenant begrensd."""
    # tenant-unscoped: sessiesnapshot voor uitsluitend deze user over diens actieve bakkerijen.
    staff = TenantStaff.objects.filter(user_id=user.pk, is_active=True)
    # tenant-unscoped: sessiesnapshot voor uitsluitend deze user over diens actieve bakkerijen.
    customers = CustomerAccount.objects.filter(user_id=user.pk, is_active=True)
    if tenant_id is not None:
        staff = staff.filter(tenant_id=tenant_id)
        customers = customers.filter(tenant_id=tenant_id)
    return {
        "staff": {
            str(row.tenant_id): {"id": row.pk, "generation": str(row.session_generation)}
            for row in staff.only("pk", "tenant_id", "session_generation")
        },
        "customer": {
            str(row.tenant_id): {"id": row.pk, "generation": str(row.session_generation)}
            for row in customers.only("pk", "tenant_id", "session_generation")
        },
    }


def tenant_session_is_current(request: HttpRequest, user: User) -> bool:
    """Een ingetrokken bakkerijrelatie wist geen geldige sessie bij andere bakkerijen."""
    tenant = getattr(request, "tenant", None)
    if user.is_superuser or tenant is None:
        return True
    snapshot = request.session.get(SNAPSHOT_KEY)
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("memberships"), dict):
        return False
    recorded = snapshot["memberships"]
    current = membership_snapshot(user, tenant.pk)
    key = str(tenant.pk)
    return all(
        isinstance(recorded.get(kind), dict) and recorded[kind].get(key) == current[kind].get(key)
        for kind in ("staff", "customer")
    )

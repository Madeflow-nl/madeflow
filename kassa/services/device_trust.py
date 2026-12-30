"""Device-trust service voor de kassa.

Een apparaat wordt één keer met het volledige wachtwoord vertrouwd; daarna
mag de pincode-unlock erop verschijnen (COMMIT_4) en blijft de sessie langer
geldig ("onthoud mij", COMMIT_5). Dit is het anker waar zowel remember-me als
de pincode-flow op leunen.

Alleen de SHA-256 hash van het device-token wordt opgeslagen (het token is een
hoge-entropie random secret, geen wachtwoord - geen salt nodig, wel een snelle
geïndexeerde lookup). Fail-closed: onbekend, leeg of ingetrokken token => niet
vertrouwd.
"""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING

from django.contrib.auth import logout
from django.core.exceptions import PermissionDenied
from django.utils import timezone

from accounts.services.session_security import KASSA_BINDING_KEY, forget_request_user
from core.models import TenantStaff
from core.services.activity_log import log_activity
from kassa.models import KassaTrustedDevice

if TYPE_CHECKING:
    from django.contrib.auth.models import User
    from django.http import HttpRequest, HttpResponse

    from core.models import Tenant

# Naam van de HttpOnly/Secure-cookie met het ruwe device-token. Wordt gezet bij
# "onthoud mij" (COMMIT_5) en gelezen door de pincode-device-gate (COMMIT_4).
DEVICE_TOKEN_COOKIE = "kassa_device"

# "Onthoud mij": sessie + device-cookie blijven 90 dagen geldig. Woont hier en niet
# in views_pin, zodat het zetten en het verversen dezelfde waarde gebruiken.
REMEMBER_ME_SECONDS = 90 * 24 * 60 * 60


def set_device_cookie(response: HttpResponse, raw_token: str) -> None:
    """Zet de device-cookie op *response* met de volle geldigheidsduur.

    Een vertrouwd toestel verloopt anders precies 90 dagen na het aanvinken van
    "onthoud mij", ook al staat het elke dag aan de balie. Het toestel valt dan
    stil terug op onbekend: geen pincode-unlock meer en, erger, geen gekoppelde
    pinterminal, waarna de kassa pin als handmatige betaling boekte. Daarom wordt
    de cookie bij elk bezoek aan de kassa opnieuw gezet (sliding expiry): wie het
    toestel gebruikt, houdt het vertrouwd; wie het 90 dagen laat liggen niet.
    Dezelfde vlaggen als bij het enrollen, anders vervangt de browser de cookie niet.
    """
    response.set_cookie(
        DEVICE_TOKEN_COOKIE,
        raw_token,
        max_age=REMEMBER_ME_SECONDS,
        secure=True,
        httponly=True,
        samesite="Lax",
    )


def hash_device_token(raw_token: str) -> str:
    """Hash een ruw device-token naar de vorm die in de DB staat."""
    return hashlib.sha256(raw_token.encode()).hexdigest()


def get_active_device(tenant: Tenant, raw_token: str) -> KassaTrustedDevice | None:
    """Het actieve (niet-ingetrokken) toestel van *tenant* voor *raw_token*, of None.

    Fail-closed: leeg token of geen match => None. Eén geïndexeerde query.
    """
    if not raw_token:
        return None
    device: KassaTrustedDevice | None = (
        KassaTrustedDevice.objects.for_tenant(tenant)
        .filter(device_token_hash=hash_device_token(raw_token), revoked_at__isnull=True)
        .first()
    )
    return device


def toestel_van(request: HttpRequest) -> KassaTrustedDevice | None:
    """Het kassatoestel van dit verzoek (device-cookie), of None. Voor de bonprinter-route."""
    tenant = getattr(request, "tenant", None)
    if tenant is None:
        return None
    return get_active_device(tenant, request.COOKIES.get(DEVICE_TOKEN_COOKIE, ""))


def may_enroll(tenant: Tenant, user: User) -> bool:
    """True als *user* een actieve medewerker van *tenant* is.

    De ``User`` is globaal: een webshopklant of medewerker van een andere bakkerij
    kan ook inloggen. Alleen een actieve TenantStaff van deze bakkerij mag een
    vertrouwd kassa-apparaat worden (BakteamROOD okt 2026, BTR-2026-0003).
    """
    return (
        user.is_active
        and TenantStaff.objects.filter(tenant=tenant, user=user, is_active=True).exists()
    )


def enroll_device(
    tenant: Tenant,
    user: User,
    raw_token: str,
    label: str = "",
    user_agent: str = "",
    request: HttpRequest | None = None,
) -> KassaTrustedDevice:
    """Vertrouw een apparaat voor *tenant*; slaat alleen de token-hash op.

    Raises:
        PermissionDenied: *user* is geen actieve medewerker van *tenant*
            (fail-closed vangnet; de kassa-login weigert dat al aan de voordeur).
    """
    if not may_enroll(tenant, user):
        raise PermissionDenied("Alleen een actieve medewerker kan dit apparaat vertrouwen.")
    device = KassaTrustedDevice.objects.create(
        tenant=tenant,
        user=user,
        device_token_hash=hash_device_token(raw_token),
        label=label,
        user_agent=user_agent,
        last_seen_at=timezone.now(),
    )
    log_activity(
        tenant=tenant,
        actor=user,
        action="kassa_device_trusted",
        target_type="kassa_trusted_device",
        target_id=device.pk,
        target_label=label or "apparaat",
        request=request,
    )
    return device


def is_trusted(tenant: Tenant, raw_token: str) -> bool:
    """True als *raw_token* een actief (niet-ingetrokken) toestel van *tenant* is.

    Fail-closed: leeg token of geen match => False. Eén geïndexeerde query, geen
    schrijfactie (de unlock-hot-path blijft licht).
    """
    return get_active_device(tenant, raw_token) is not None


def revoke_device(
    device: KassaTrustedDevice,
    actor: User | None = None,
    request: HttpRequest | None = None,
) -> None:
    """Trek een vertrouwd apparaat in (noodknop). Idempotent."""
    if device.revoked_at is not None:
        return
    device.revoked_at = timezone.now()
    device.save(update_fields=["revoked_at"])
    log_activity(
        tenant=device.tenant,
        actor=actor,
        action="kassa_device_revoked",
        target_type="kassa_trusted_device",
        target_id=device.pk,
        target_label=device.label or "apparaat",
        request=request,
    )


def revoke_all(
    tenant: Tenant,
    actor: User | None = None,
    request: HttpRequest | None = None,
) -> int:
    """Trek alle actieve apparaten van *tenant* in. Retourneert het aantal."""
    count = 0
    for device in KassaTrustedDevice.objects.for_tenant(tenant).filter(revoked_at__isnull=True):
        revoke_device(device, actor=actor, request=request)
        count += 1
    return count


def bound_session_is_current(request: HttpRequest) -> bool:
    """Een opgeslagen binding geldt op iedere host; de devicecookie bepaalt dit niet."""
    if KASSA_BINDING_KEY not in request.session:
        return True
    binding = request.session[KASSA_BINDING_KEY]
    if not isinstance(binding, dict) or not all(
        type(binding.get(key)) is int and binding[key] > 0 for key in ("device_id", "tenant_id")
    ):
        return False
    return KassaTrustedDevice.objects.filter(
        pk=binding["device_id"], tenant_id=binding["tenant_id"], revoked_at__isnull=True
    ).exists()


def bind_session_to_device(request: HttpRequest, device: KassaTrustedDevice) -> None:
    """Bind na bewezen PIN/remember-login, ook als intrekken precies tegelijk gebeurt."""
    # audit: geen gebruikersactie - de login/enroll is al gelogd door de bestaande caller.
    request.session[KASSA_BINDING_KEY] = {"device_id": device.pk, "tenant_id": device.tenant_id}
    if not bound_session_is_current(request):
        logout(request)
        forget_request_user(request)

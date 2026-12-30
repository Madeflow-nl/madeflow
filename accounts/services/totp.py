"""TOTP-2FA service-laag (backoffice).

Vangnet onder de buitendeur (``TotpCodeForm``): de échte token-match tegen het
``TOTPDevice`` gebeurt hier, fail-closed. Enforcement (wie híer doorheen moet) zit
niet in deze laag maar in de gate van COMMIT_08.
"""

from __future__ import annotations

import base64
from typing import TYPE_CHECKING
from urllib.parse import quote

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.translation import gettext_lazy
from django_otp.plugins.otp_totp.models import TOTPDevice

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser
    from django.http import HttpRequest

    from core.models import Tenant, TenantStaff

_DEVICE_NAME = "default"
MULTI_TENANT_TOTP_RESET_ERROR = gettext_lazy(
    "Tweestapsverificatie kan niet worden gereset omdat deze gebruiker ook bij een andere "
    "bakkerij hoort. Neem contact op met MadeFlow-support."
)
SUPERUSER_TOTP_RESET_ERROR = gettext_lazy(
    "Tweestapsverificatie van een platformbeheerder kan niet vanuit een bakkerij worden "
    "gereset. Neem contact op met MadeFlow-support."
)


def has_other_tenant_membership(staff: TenantStaff) -> bool:
    """Of de globale user naast ``staff`` nog een andere tenantrelatie heeft."""
    from core.models import TenantStaff

    return (
        TenantStaff.objects.filter(user_id=staff.user_id)
        .exclude(tenant_id=staff.tenant_id)
        .exists()
    )


@transaction.atomic
def get_or_create_enrollment_device(user: AbstractBaseUser) -> TOTPDevice:
    """Geef het **ong-confirmed** inschrijf-device van ``user``, maak het zo nodig aan.

    Idempotent: herhaald openen van de enroll-pagina hergebruikt hetzelfde device
    (en dus dezelfde QR/secret) tot het bevestigd is. Geeft NOOIT een al-bevestigd
    device terug — de caller (``totp_enroll``) weert al-ingeschreven users, zodat de
    QR (= het secret) van een bevestigd device nooit opnieuw getoond wordt (2FA-bypass).
    """
    # audit: geen gebruikersactie - voorbereidend device voor de QR; de echte
    # enrollment-actie ("totp_enrolled") wordt in de view (totp_enroll) gelogd.
    get_user_model().objects.select_for_update().only("pk").get(pk=user.pk)
    device = TOTPDevice.objects.filter(user=user, confirmed=False).first()
    if device is None:
        device = TOTPDevice.objects.create(user=user, name=_DEVICE_NAME, confirmed=False)
    return device


def has_confirmed_device(user: AbstractBaseUser) -> bool:
    """Of ``user`` al een bevestigd TOTP-device heeft (= is ingeschreven)."""
    return bool(TOTPDevice.objects.filter(user=user, confirmed=True).exists())


def mag_zelf_koppelen(user: AbstractBaseUser) -> bool:
    """Of ``user`` via het web zelf een 2FA-apparaat mag koppelen.

    Een superuser zonder bevestigd apparaat niet: wie zijn wachtwoord heeft, zou anders zijn
    eigen telefoon koppelen en alle bakkerijen zien. Een nieuwe beheerder koppelt eerst als
    gewoon account en wordt daarna gepromoveerd (``manage.py maak_superuser``). Eigenaren en
    medewerkers koppelen zelf (onboarding).
    """
    return not getattr(user, "is_superuser", False) or has_confirmed_device(user)


def build_provisioning_uri(device: TOTPDevice, issuer: str, label: str) -> str:
    """``otpauth://``-URI met een leesbare ``issuer`` (de bakkerijnaam).

    Zo toont de Authenticator-app "Bakkerij: gebruiker" met context, i.p.v. een
    kale username zonder herkenning. De secret/parameters matchen het device, dus
    de codes blijven kloppen bij verify.
    """
    secret = base64.b32encode(device.bin_key).decode("ascii").rstrip("=")
    iss, lbl = quote(issuer), quote(label)
    return (
        f"otpauth://totp/{iss}:{lbl}?secret={secret}&issuer={iss}"
        f"&algorithm=SHA1&digits={device.digits}&period={device.step}"
    )


def reset_totp(
    *,
    staff: TenantStaff,
    tenant: Tenant,
    actor: AbstractBaseUser | AnonymousUser,
    request: HttpRequest | None = None,
) -> TenantStaff:
    """Wis globale TOTP-data alleen vanuit een bewezen single-tenant ownercontext.

    De medewerker schrijft bij de eerstvolgende login opnieuw in. Idempotent (zonder
    device verandert er niets). Form en view zijn niet vertrouwd als enige grens: deze
    service valideert doelstaff, actieve owneractor en alle tenantrelaties opnieuw.
    """
    from accounts.models import TotpRecoveryCode
    from accounts.services.session_security import revoke_user_sessions
    from core.models import TenantStaff
    from core.services.activity_log import log_activity

    actor_id = getattr(actor, "pk", None)
    if not actor_id or not actor.is_authenticated or not getattr(actor, "is_active", False):
        raise ValidationError("2FA-reset vereist een actieve eigenaar binnen deze bakkerij.")

    with transaction.atomic():
        if staff.pk is None:
            raise ValidationError("Medewerker niet gevonden.")
        get_user_model().objects.select_for_update().only("pk").get(pk=staff.user_id)
        target_staff: TenantStaff | None = (
            TenantStaff.objects.select_for_update()
            .select_related("user")
            .filter(pk=staff.pk, tenant=tenant, user_id=staff.user_id)
            .first()
        )
        if target_staff is None:
            raise ValidationError("Medewerker niet gevonden.")
        actor_is_owner = TenantStaff.objects.select_for_update().filter(
            user_id=actor_id,
            tenant=tenant,
            is_active=True,
            role=TenantStaff.ROLE_OWNER,
        )
        if not actor_is_owner.exists():
            raise ValidationError("2FA-reset vereist een actieve eigenaar binnen deze bakkerij.")
        if target_staff.user.is_superuser:
            raise ValidationError(SUPERUSER_TOTP_RESET_ERROR)
        if has_other_tenant_membership(target_staff):
            raise ValidationError(MULTI_TENANT_TOTP_RESET_ERROR)

        TOTPDevice.objects.filter(user=target_staff.user).delete()
        TotpRecoveryCode.objects.filter(user=target_staff.user).delete()
        revoke_user_sessions(target_staff.user)
        log_activity(
            tenant=tenant,
            actor=actor,
            action="totp_reset_door_eigenaar",
            target_type="user",
            target_id=target_staff.user_id,
            target_label=target_staff.user.get_username(),
            request=request,
        )
    return target_staff


def format_secret_key(device: TOTPDevice) -> str:
    """Het base32-secret in groepjes van 4, voor handmatig invoeren in de app.

    Bedoeld voor wie op de telefoon zelf zit (en de QR dus niet kan scannen): de
    code met de hand in de Authenticator-app typen i.p.v. scannen.
    """
    secret = base64.b32encode(device.bin_key).decode("ascii").rstrip("=")
    return " ".join(secret[i : i + 4] for i in range(0, len(secret), 4))


@transaction.atomic
def confirm_enrollment(user: AbstractBaseUser, code: str) -> TOTPDevice | None:
    """Bevestig de inschrijving als ``code`` klopt tegen het inschrijf-device.

    Fail-closed: geen device, of een code die niet matcht → ``None`` (geen
    bevestiging). Bij succes wordt het device ``confirmed=True`` en teruggegeven
    (zodat de caller de sessie als geverifieerd kan markeren).
    """
    # audit: geen gebruikersactie - de view (totp_enroll) logt "totp_enrolled" na
    # succes; deze service heeft geen request/tenant-context voor log_activity.
    get_user_model().objects.select_for_update().only("pk").get(pk=user.pk)
    device = TOTPDevice.objects.filter(user=user, confirmed=False).first()
    if device is None:
        return None
    if not device.verify_token(code):
        return None
    device.confirmed = True
    device.save(update_fields=["confirmed"])
    return device


@transaction.atomic
def verify_login_code(user: AbstractBaseUser, code: str) -> TOTPDevice | None:
    """Geef het bevestigde device terug als ``code`` klopt, anders ``None``.

    Fail-closed: geen bevestigd device of geen match → ``None``. ``verify_token``
    consumeert de code (replay-bescherming) en throttelt herhaalde misser.
    """
    get_user_model().objects.select_for_update().only("pk").get(pk=user.pk)
    device = TOTPDevice.objects.filter(user=user, confirmed=True).first()
    if device is None:
        return None
    if not device.verify_token(code):
        return None
    return device

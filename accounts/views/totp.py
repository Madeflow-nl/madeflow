"""Backoffice TOTP-2FA: inschrijven (QR) + code verifiëren.

Server-rendered schermen. De buitendeur is ``TotpCodeForm``; de token-match zit in
``accounts.services.totp`` (twee lagen). Na verificatie redirect naar de door de
enforcement-gate bewaarde ``totp_next`` (sessie) of de backoffice-landing.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from functools import wraps
from typing import cast
from urllib.parse import quote, urlsplit

import django_otp
import segno
from django.conf import settings
from django.contrib.auth import HASH_SESSION_KEY, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.db import transaction
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django_otp.plugins.otp_totp.models import TOTPDevice
from django_ratelimit.decorators import ratelimit

from accounts.forms import TotpCodeForm, TotpRecoveryForm
from accounts.middleware_totp import GEEN_BESTEMMING
from accounts.services.session_security import (
    SNAPSHOT_KEY,
    forget_request_user,
    session_is_current,
    stamp_authenticated_session,
    tenant_session_is_current,
)
from accounts.services.totp import (
    build_provisioning_uri,
    confirm_enrollment,
    format_secret_key,
    get_or_create_enrollment_device,
    has_confirmed_device,
    mag_zelf_koppelen,
    verify_login_code,
)
from accounts.services.totp_recovery import consume_code, generate_codes
from accounts.services.totp_trust import make_trust_token
from branding.services import get_app_title
from core.services.activity_log import log_activity

logger = logging.getLogger(__name__)


def _qr_data_uri(config_url: str) -> str:
    """Server-gerenderde QR (SVG data-URI) van de TOTP-provisioning-URI."""
    return str(segno.make(config_url, error="m").svg_data_uri(scale=5, border=2))


def _set_trust_cookie(
    response: HttpResponse, user: User, tenant_id: int, request: HttpRequest
) -> None:
    """Markeer dit apparaat 30 dagen als vertrouwd (signed cookie, los van de sessie)."""
    response.set_cookie(
        settings.TOTP_TRUST_COOKIE,
        make_trust_token(user, tenant_id, session_snapshot=request.session.get(SNAPSHOT_KEY, {})),
        max_age=settings.TOTP_TRUST_MAX_AGE,
        secure=True,
        httponly=True,
        samesite="Lax",
    )


def _post_verify_redirect(request: HttpRequest) -> str:
    """Bestemming na verificatie: de door de gate bewaarde ``totp_next`` of de landing.

    De waarde komt uit de sessie (door de gate gezet), niet uit de URL — toch nog
    door ``url_has_allowed_host_and_scheme`` als verdediging in de diepte.
    """
    target: str = request.session.pop("totp_next", "")
    if urlsplit(target).path in GEEN_BESTEMMING:
        return settings.LOGIN_REDIRECT_URL
    if target and url_has_allowed_host_and_scheme(
        target, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return target
    return settings.LOGIN_REDIRECT_URL


def _with_current_session(
    view: Callable[[HttpRequest], HttpResponse],
) -> Callable[[HttpRequest], HttpResponse]:
    """Serialiseer bewijs en device-mutaties met reset; controleer een late request opnieuw."""

    @wraps(view)
    def protected(request: HttpRequest) -> HttpResponse:
        with transaction.atomic():
            current = User.objects.select_for_update().get(pk=cast(User, request.user).pk)
            if (
                not current.is_active
                or request.session.get(HASH_SESSION_KEY) != current.get_session_auth_hash()
                or not session_is_current(request, current)
            ):
                logout(request)
                forget_request_user(request)
                return redirect("login")
            if not tenant_session_is_current(request, current):
                forget_request_user(request)
                return redirect("login")
            return view(request)

    return protected


@login_required
@_with_current_session
def totp_enroll(request: HttpRequest) -> HttpResponse:
    """Toon de QR + codeveld; bij een geldige code wordt het device bevestigd.

    Al ingeschreven? Dan nooit de QR (= het secret) opnieuw tonen — dat zou wie het
    wachtwoord kent het tweede factor laten scannen (2FA-bypass). Stuur door naar verify.
    """
    user = cast(User, request.user)  # login_required garandeert auth
    if not mag_zelf_koppelen(user):
        # Vóór get_or_create_enrollment_device: anders ontstaat er al een secret.
        logger.warning("beveiliging_superuser_koppelen_geweigerd gebruiker=%d", user.pk)
        return render(request, "auth/totp_superuser_geblokkeerd.html", status=403)
    if has_confirmed_device(user):
        return redirect("totp-verify")
    device = get_or_create_enrollment_device(user)
    form = TotpCodeForm(request.POST or None)

    if request.method == "POST" and form.is_valid():
        confirmed = confirm_enrollment(user, form.cleaned_data["code"])
        if confirmed is not None:
            django_otp.login(request, confirmed)
            codes = generate_codes(user)
            log_activity(
                tenant=request.tenant,  # type: ignore[attr-defined]
                actor=user,
                action="totp_enrolled",
                target_type="user",
                target_id=user.pk,
                target_label=user.get_username(),
                request=request,
            )
            # Herstelcodes één keer tonen (daarna alleen de hashes). Download-link
            # server-side als data-URI (geen inline JS -> geen CSP-gedoe).
            download_href = "data:text/plain;charset=utf-8," + quote("\n".join(codes))
            return render(
                request,
                "auth/totp_recovery_codes.html",
                {"codes": codes, "download_href": download_href},
            )
        form.add_error("code", _("Code klopt niet of is verlopen. Probeer het opnieuw."))

    issuer = get_app_title(getattr(request, "tenant", None)) or "MadeFlow"
    provisioning_uri = build_provisioning_uri(device, issuer, user.get_username())
    context = {
        "form": form,
        "qr_data_uri": _qr_data_uri(provisioning_uri),
        "provisioning_uri": provisioning_uri,  # otpauth:// deeplink (op-je-telefoon-pad)
        "manual_key": format_secret_key(device),
    }
    return render(request, "auth/totp_enroll.html", context)


@login_required
@_with_current_session
def totp_verify(request: HttpRequest) -> HttpResponse:
    """Vraag de 6-cijfercode; bij een match wordt de sessie als geverifieerd gemarkeerd."""
    user = cast(User, request.user)  # login_required garandeert auth
    form = TotpCodeForm(request.POST or None)

    if request.method == "POST" and form.is_valid():
        device = verify_login_code(user, form.cleaned_data["code"])
        if device is not None:
            django_otp.login(request, device)
            response = redirect(_post_verify_redirect(request))
            if form.cleaned_data["trust_device"]:
                _set_trust_cookie(response, user, request.tenant.pk, request)  # type: ignore[attr-defined]
                log_activity(
                    tenant=request.tenant,  # type: ignore[attr-defined]
                    actor=user,
                    action="totp_device_trusted",
                    target_type="user",
                    target_id=user.pk,
                    target_label=user.get_username(),
                    request=request,
                )
            return response
        form.add_error("code", "Code klopt niet of is verlopen — probeer opnieuw.")

    context = {"form": form}
    return render(request, "auth/totp_verify.html", context)


@login_required
@ratelimit(key="user", rate="5/h", method="POST", block=True)  # type: ignore[untyped-decorator]
@_with_current_session
def totp_recovery_login(request: HttpRequest) -> HttpResponse:
    """Inloggen met een herstelcode als de Authenticator-telefoon kwijt is.

    Ratelimit per user (5/uur): wie het wachtwoord al heeft, kan de herstelcode
    (de 2e factor) anders ongelimiteerd brute-forcen. Sluit die 2FA-bypass.
    """
    user = cast(User, request.user)  # login_required garandeert auth
    form = TotpRecoveryForm(request.POST or None)

    if request.method == "POST" and form.is_valid():
        if consume_code(user, form.cleaned_data["code"]):
            stamp_authenticated_session(request, user, preserve_scope=True)
            if not request.user.is_authenticated:
                return redirect("login")
            device = TOTPDevice.objects.filter(user=user, confirmed=True).first()
            if device is not None:
                django_otp.login(request, device)
            log_activity(
                tenant=request.tenant,  # type: ignore[attr-defined]
                actor=user,
                action="totp_recovery_used",
                target_type="user",
                target_id=user.pk,
                target_label=user.get_username(),
                request=request,
            )
            return redirect(_post_verify_redirect(request))
        form.add_error("code", "Deze herstelcode is ongeldig of al gebruikt.")

    context = {"form": form}
    return render(request, "auth/totp_recovery_login.html", context)

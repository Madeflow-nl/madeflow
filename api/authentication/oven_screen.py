"""Dedicated DRF-authenticatie voor het fysieke oven-screen."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, NoReturn

from rest_framework.authentication import BaseAuthentication, get_authorization_header
from rest_framework.exceptions import AuthenticationFailed

from core.models import Tenant
from production.services.oven_screen_device import get_active_oven_screen_device

AUTHENTICATION_FAILED = "Authentication failed."


@dataclass(frozen=True, slots=True)
class OvenScreenPrincipal:
    """Minimale identiteit zonder user-, sessie- of credentialgegevens."""

    device_id: int
    tenant_id: int

    @property
    def is_authenticated(self) -> bool:
        return True

    @property
    def is_anonymous(self) -> bool:
        return False

    def __str__(self) -> str:
        return f"OvenScreenPrincipal device={self.device_id} tenant={self.tenant_id}"


def _authentication_failed() -> NoReturn:
    raise AuthenticationFailed(AUTHENTICATION_FAILED, code="authentication_failed")


class OvenScreenAuthentication(BaseAuthentication):  # type: ignore[misc]
    """Authenticeer exact ``Authorization: OvenScreen <secret>`` binnen hosttenant."""

    scheme = b"OvenScreen"

    def authenticate(self, request: Any) -> tuple[OvenScreenPrincipal, None]:
        header = get_authorization_header(request)
        parts = header.split(b" ")
        if len(parts) != 2 or parts[0] != self.scheme or not parts[1]:
            _authentication_failed()
        try:
            raw_secret = parts[1].decode("ascii")
        except UnicodeDecodeError:
            _authentication_failed()

        tenant = getattr(request, "tenant", None)
        if not isinstance(tenant, Tenant):
            _authentication_failed()
        device = get_active_oven_screen_device(tenant=tenant, raw_secret=raw_secret)
        if device is None:
            _authentication_failed()
        principal = OvenScreenPrincipal(device_id=device.pk, tenant_id=tenant.pk)
        return principal, None

    def authenticate_header(self, request: Any) -> str:
        return self.scheme.decode("ascii")

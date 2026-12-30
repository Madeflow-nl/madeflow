"""Dedicated DRF-authenticatie voor de pakbon-print-agent.

Spiegel van ``api.authentication.oven_screen``: eigen scheme, eigen principal,
lookup via de credential-service uit ``orders``. Geen sessie, geen user, geen
CSRF; elk foutpad geeft dezelfde generieke 401.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, NoReturn

from rest_framework.authentication import BaseAuthentication, get_authorization_header
from rest_framework.exceptions import AuthenticationFailed

from core.models import Tenant
from orders.services.pakbon_print_agent import get_active_pakbon_print_agent

AUTHENTICATION_FAILED = "Authentication failed."


@dataclass(frozen=True, slots=True)
class PakbonPrintAgentPrincipal:
    """Minimale identiteit zonder user-, sessie- of credentialgegevens."""

    agent_id: int
    tenant_id: int

    @property
    def is_authenticated(self) -> bool:
        return True

    @property
    def is_anonymous(self) -> bool:
        return False

    def __str__(self) -> str:
        return f"PakbonPrintAgentPrincipal agent={self.agent_id} tenant={self.tenant_id}"


def _authentication_failed() -> NoReturn:
    raise AuthenticationFailed(AUTHENTICATION_FAILED, code="authentication_failed")


class PakbonPrintAgentAuthentication(BaseAuthentication):  # type: ignore[misc]
    """Authenticeer exact ``Authorization: PakbonPrintAgent <secret>`` binnen de hosttenant."""

    scheme = b"PakbonPrintAgent"

    def authenticate(self, request: Any) -> tuple[PakbonPrintAgentPrincipal, None]:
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
        agent = get_active_pakbon_print_agent(tenant=tenant, raw_secret=raw_secret)
        if agent is None:
            _authentication_failed()
        principal = PakbonPrintAgentPrincipal(agent_id=agent.pk, tenant_id=tenant.pk)
        return principal, None

    def authenticate_header(self, request: Any) -> str:
        return self.scheme.decode("ascii")

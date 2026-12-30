"""Dedicated DRF-authenticatie voor de agent-ingang (ADR-0018).

Eigen schema ``Agent``, eigen principal zonder user of sessie, lookup via
``api.services.agent_token.vind`` binnen de hosttenant. Elk foutpad geeft dezelfde 401.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, NoReturn

from rest_framework.authentication import BaseAuthentication, get_authorization_header
from rest_framework.exceptions import AuthenticationFailed

from api.models import AgentToken
from api.services.agent_token import vind
from core.models import Tenant

AUTHENTICATION_FAILED = "Authentication failed."


@dataclass(frozen=True, slots=True)
class AgentPrincipal:
    """De sleutel als identiteit: geen user-, sessie- of geheimgegevens (ADR-0018 Regel 2)."""

    token_id: int
    tenant_id: int
    scopes: tuple[str, ...]
    label: str

    @property
    def is_authenticated(self) -> bool:
        return True

    @property
    def is_anonymous(self) -> bool:
        return False

    def heeft_scope(self, scope: str) -> bool:
        return scope in self.scopes

    def __str__(self) -> str:
        return f"AgentPrincipal token={self.token_id} tenant={self.tenant_id}"


def _authentication_failed() -> NoReturn:
    raise AuthenticationFailed(AUTHENTICATION_FAILED, code="authentication_failed")


class AgentTokenAuthentication(BaseAuthentication):  # type: ignore[misc]
    """Authenticeer exact ``Authorization: Agent <geheim>`` binnen de hosttenant."""

    scheme = b"Agent"

    def authenticate(self, request: Any) -> tuple[AgentPrincipal, AgentToken]:
        header = get_authorization_header(request)
        parts = header.split(b" ")
        if len(parts) != 2 or parts[0] != self.scheme or not parts[1]:
            _authentication_failed()
        try:
            geheim = parts[1].decode("ascii")
        except UnicodeDecodeError:
            _authentication_failed()
        tenant = getattr(request, "tenant", None)
        if not isinstance(tenant, Tenant):
            _authentication_failed()
        token = vind(tenant=tenant, geheim=geheim)
        if token is None:
            _authentication_failed()
        principal = AgentPrincipal(
            token_id=token.pk, tenant_id=tenant.pk, scopes=tuple(token.scopes), label=token.label
        )
        return principal, token

    def authenticate_header(self, request: Any) -> str:
        return self.scheme.decode("ascii")

"""DRF-authenticatie voor de printbrug (PLAN_BONPRINTERS C5, ADR-0024 Regel 3).

Spiegel van ``api.authentication.pakbon_print_agent``: eigen scheme, eigen principal, lookup via
``kassa.services.printbrug``. Geen sessie, geen user, geen CSRF; elk foutpad geeft dezelfde 401.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, NoReturn

from rest_framework.authentication import BaseAuthentication, get_authorization_header
from rest_framework.exceptions import AuthenticationFailed

from core.models import Tenant
from kassa.services.printbrug import actieve_printbrug

AUTHENTICATION_FAILED = "Authentication failed."


@dataclass(frozen=True, slots=True)
class PrintBrugPrincipal:
    """Minimale identiteit zonder user-, sessie- of sleutelgegevens."""

    brug_id: int
    tenant_id: int

    @property
    def is_authenticated(self) -> bool:
        return True

    @property
    def is_anonymous(self) -> bool:
        return False

    def __str__(self) -> str:
        return f"PrintBrugPrincipal brug={self.brug_id} tenant={self.tenant_id}"


def _mislukt() -> NoReturn:
    raise AuthenticationFailed(AUTHENTICATION_FAILED, code="authentication_failed")


class PrintBrugAuthentication(BaseAuthentication):  # type: ignore[misc]
    """Authenticeer exact ``Authorization: PrintBrug <sleutel>`` binnen de hosttenant."""

    scheme = b"PrintBrug"

    def authenticate(self, request: Any) -> tuple[PrintBrugPrincipal, None]:
        delen = get_authorization_header(request).split(b" ")
        if len(delen) != 2 or delen[0] != self.scheme or not delen[1]:
            _mislukt()
        try:
            raw_secret = delen[1].decode("ascii")
        except UnicodeDecodeError:
            _mislukt()
        tenant = getattr(request, "tenant", None)
        if not isinstance(tenant, Tenant):
            _mislukt()
        brug = actieve_printbrug(tenant=tenant, raw_secret=raw_secret)
        if brug is None:
            _mislukt()
        return PrintBrugPrincipal(brug_id=brug.pk, tenant_id=tenant.pk), None

    def authenticate_header(self, request: Any) -> str:
        return self.scheme.decode("ascii")

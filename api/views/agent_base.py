"""Gedeelde grens van alle agent-routes (ADR-0018): noodschakelaar, remmen, scope-permissie.

Elke agent-view erft van ``AgentAPIView`` en zet ``agent_scope`` (of ``None`` voor de ping)
en ``agent_schrijft``. Volgorde in ``initial``: noodschakelaar (404), foutenrem per IP,
IP-throttle, authenticatie (telt fouten), permissie, throttle per sleutel.
"""

from __future__ import annotations

import time
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone
from rest_framework.exceptions import AuthenticationFailed, NotFound, Throttled
from rest_framework.permissions import BasePermission
from rest_framework.request import Request
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.views import APIView

from accounts.axes_helpers import get_client_ip
from api.authentication.agent_token import AgentPrincipal, AgentTokenAuthentication
from api.models import AgentCallLog, AgentScope, AgentToken
from api.services import agent_ontgrendel

FOUTEN_PER_MINUUT = 10
LAATST_GEBRUIKT_INTERVAL = timedelta(minutes=1)


def agent_ingang_aan(request: Request) -> bool:
    """Beide schakelaars aan: platform (env) en tenantvlag (ADR-0018 Regel 7)."""
    tenant = getattr(request, "tenant", None)
    return bool(getattr(settings, "AGENT_API_ENABLED", False)) and bool(
        getattr(tenant, "agent_api_actief", False)
    )


class HeeftAgentScope(BasePermission):  # type: ignore[misc]
    """Alleen de agentprincipal op zijn eigen hosttenant, met de scope van de view."""

    def has_permission(self, request: Request, view: Any) -> bool:
        principal = request.user
        tenant = getattr(request, "tenant", None)
        if not isinstance(principal, AgentPrincipal) or tenant is None:
            return False
        if principal.tenant_id != tenant.pk:
            return False
        scope = getattr(view, "agent_scope", None)
        if scope is None:
            return True
        if not principal.heeft_scope(scope):
            return False
        if scope == AgentScope.BEHEER and agent_ontgrendel.actieve(principal.token_id) is None:
            self.message = "Sleutel op slot: ontgrendel eerst met een code uit je authenticator."
            return False
        return True


class AgentIPThrottle(SimpleRateThrottle):  # type: ignore[misc]
    """Ruime rem per bron-IP op alle agent-verzoeken, vóór de sleutelcontrole."""

    scope = "agent_ip"
    rate = "120/m"

    def get_cache_key(self, request: Request, view: Any) -> str | None:
        return str(
            self.cache_format % {"scope": self.scope, "ident": get_client_ip(request._request)}
        )


class _AgentSleutelThrottle(SimpleRateThrottle):  # type: ignore[misc]
    def get_cache_key(self, request: Request, view: Any) -> str | None:
        principal = request.user
        if not isinstance(principal, AgentPrincipal):
            return None
        return str(self.cache_format % {"scope": self.scope, "ident": principal.token_id})


class AgentLeesThrottle(_AgentSleutelThrottle):
    scope = "agent_lezen"
    rate = "60/m"


class AgentOntgrendelThrottle(_AgentSleutelThrottle):
    """Strenge rem op ontgrendelpogingen per sleutel (ADR-0019 Regel 3)."""

    scope = "agent_ontgrendelen"
    rate = "5/m"


class AgentSchrijfThrottle(_AgentSleutelThrottle):
    scope = "agent_schrijven"
    rate = "30/h"


class AgentInkoopSchrijfThrottle(_AgentSleutelThrottle):
    """Eigen rem voor de inkoopsleutel: een inhaalronde heeft tientallen leveringen (Regel 8)."""

    scope = "agent_inkoop_schrijven"
    rate = "200/h"


def schrijfrem(agent_scope: str | None) -> SimpleRateThrottle:
    """De schrijfrem die bij de scope van de view hoort."""
    if agent_scope == AgentScope.INKOOP_SCHRIJVEN:
        return AgentInkoopSchrijfThrottle()
    return AgentSchrijfThrottle()


def _foutsleutel(request: Request) -> str:
    return f"agent_fout:{get_client_ip(request._request)}"


class AgentAPIView(APIView):  # type: ignore[misc]
    authentication_classes = [AgentTokenAuthentication]
    permission_classes = [HeeftAgentScope]
    agent_scope: str | None = None
    agent_schrijft = False
    agent_tool = ""

    def initial(self, request: Request, *args: Any, **kwargs: Any) -> None:
        self._agent_start = time.monotonic()
        self.agent_ids: list[int] = []
        if not agent_ingang_aan(request):
            raise NotFound()
        self.format_kwarg = self.get_format_suffix(**kwargs)
        neg = self.perform_content_negotiation(request)
        request.accepted_renderer, request.accepted_media_type = neg
        request.version, request.versioning_scheme = self.determine_version(
            request, *args, **kwargs
        )
        if cache.get(_foutsleutel(request), 0) >= FOUTEN_PER_MINUUT:
            raise Throttled(wait=60)
        ip_rem = AgentIPThrottle()
        if not ip_rem.allow_request(request, self):
            raise Throttled(wait=ip_rem.wait())
        try:
            self.perform_authentication(request)
        except AuthenticationFailed:
            sleutel = _foutsleutel(request)
            cache.add(sleutel, 0, 60)
            cache.incr(sleutel)
            raise
        self.check_permissions(request)
        rem = schrijfrem(self.agent_scope) if self.agent_schrijft else AgentLeesThrottle()
        if not rem.allow_request(request, self):
            raise Throttled(wait=rem.wait())
        self._markeer_gebruik(request)

    def finalize_response(self, request: Request, response: Any, *args: Any, **kwargs: Any) -> Any:
        response = super().finalize_response(request, response, *args, **kwargs)
        self._log_aanroep(request, response.status_code)
        return response

    def _log_aanroep(self, request: Request, status_code: int) -> None:
        """Oproeplog: niet bij een uitgeschakelde ingang (404) of een rem (429)."""
        if status_code in (404, 429) or not agent_ingang_aan(request):
            return
        token = getattr(request, "_auth", None)
        token = token if isinstance(token, AgentToken) else None
        start = getattr(self, "_agent_start", time.monotonic())
        AgentCallLog.objects.create(
            tenant=request.tenant,
            token=token,
            tool=self.agent_tool or type(self).__name__,
            status_code=status_code,
            duur_ms=int((time.monotonic() - start) * 1000),
            ids=[i for i in getattr(self, "agent_ids", []) if isinstance(i, int)][:50],
            ip=get_client_ip(request._request),
        )

    def _markeer_gebruik(self, request: Request) -> None:
        """``last_used_at`` en ``last_used_ip`` hooguit eens per minuut (ADR-0018 Regel 6)."""
        token = request.auth
        if not isinstance(token, AgentToken):
            return
        nu = timezone.now()
        if token.last_used_at is not None and nu - token.last_used_at < LAATST_GEBRUIKT_INTERVAL:
            return
        AgentToken.objects.for_tenant(request.tenant).filter(pk=token.pk).update(
            last_used_at=nu, last_used_ip=get_client_ip(request._request)
        )

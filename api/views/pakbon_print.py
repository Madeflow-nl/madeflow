"""Dunne HTTP-laag: de pakbonnen van een dag als PDF voor de print-agent.

Spiegel van ``api/views/oven_screen.py``: eigen authenticatie, eigen permission
(principal hoort bij de hosttenant), eigen IP-throttle, alleen GET. De PDF wordt
gestreamd en komt nooit in ``media/``. Elke geslaagde call registreert een
``PakbonPrintRun``, ook een lege dag (204).
"""

from __future__ import annotations

import logging
from typing import Any

from django.http import HttpResponse
from rest_framework import status
from rest_framework.exceptions import (
    AuthenticationFailed,
    MethodNotAllowed,
    PermissionDenied,
    Throttled,
)
from rest_framework.permissions import BasePermission
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.views import APIView

from accounts.axes_helpers import get_client_ip
from api.authentication.pakbon_print_agent import (
    PakbonPrintAgentAuthentication,
    PakbonPrintAgentPrincipal,
)
from api.serializers.pakbon_print import PakbonPrintDagQuerySerializer
from branding.services_packbon import get_packbon_paper_size
from orders.models import PakbonPrintAgent
from orders.pdf.pdf_service import generate_batch_packing_slip_pdf
from orders.services.pakbon_batch import pakbon_orders_voor_dag, verzamel_pakbonnen
from orders.services.pakbon_print_run import registreer_print_run

logger = logging.getLogger(__name__)


class PakbonPrintAgentPermission(BasePermission):  # type: ignore[misc]
    """Laat uitsluitend de dedicated principal op zijn eigen hosttenant toe."""

    def has_permission(self, request: Request, view: Any) -> bool:
        principal = request.user
        tenant = getattr(request, "tenant", None)
        return (
            isinstance(principal, PakbonPrintAgentPrincipal)
            and tenant is not None
            and principal.tenant_id == tenant.pk
        )


class PakbonPrintAgentIPRateThrottle(SimpleRateThrottle):  # type: ignore[misc]
    """Blokkeer na tien requests per minuut en bron-IP, ongeacht de methode.

    Ook POST/PUT/HEAD tellen mee: ``initial()`` draait vóór de 405-check, dus
    anders zou een niet-GET met een fout token de tokencheck ongelimiteerd raken.
    """

    scope = "pakbon_print"
    rate = "10/m"

    def get_ident(self, request: Request) -> str:
        """Echte client-IP achter Cloudflare en Caddy (CF-Connecting-IP, anders REMOTE_ADDR).

        DRF's standaard leest X-Forwarded-For of het Docker-IP van Caddy; dan is
        de emmer of platformbreed (en een lockout-pad nu de teller vóór de
        tokencheck loopt) of door de client te roteren. Zelfde helper en
        fail-closed keuze als axes en django-ratelimit (redteam R5).
        """
        return get_client_ip(request._request)

    def get_cache_key(self, request: Request, view: Any) -> str | None:
        return str(self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)})


class PakbonPrintDagView(APIView):  # type: ignore[misc]
    """Lever de pakbonnen van een dag als PDF (200), of 204 als er niets te printen is."""

    authentication_classes = [PakbonPrintAgentAuthentication]
    permission_classes = [PakbonPrintAgentPermission]
    throttle_classes = [PakbonPrintAgentIPRateThrottle]
    http_method_names = ["get"]

    def initial(self, request: Request, *args: Any, **kwargs: Any) -> None:
        """Teller vóór de tokencheck, zodat ook foute tokens onder de 10/m vallen.

        DRF doet standaard eerst authenticatie en pas daarna de throttle; een
        stroom foute secrets zou dan per request een query kosten zonder limiet
        (koude blik 18 sep 2026). De throttle is IP-gebaseerd en heeft de
        principal niet nodig.
        """
        self.format_kwarg = self.get_format_suffix(**kwargs)
        request.accepted_renderer, request.accepted_media_type = self.perform_content_negotiation(
            request
        )
        request.version, request.versioning_scheme = self.determine_version(
            request, *args, **kwargs
        )
        self.check_throttles(request)
        self.perform_authentication(request)
        self.check_permissions(request)

    def get(self, request: Request) -> HttpResponse:
        serializer = PakbonPrintDagQuerySerializer(data=request.query_params)
        if not serializer.is_valid():
            ongeldig: HttpResponse = Response(
                {"code": "invalid_datum", "errors": serializer.errors},
                status=status.HTTP_400_BAD_REQUEST,
            )
            return ongeldig
        datum = serializer.gevraagde_datum()
        tenant = request.tenant
        agent = (
            PakbonPrintAgent.objects.for_tenant(tenant)
            .filter(pk=request.user.agent_id, revoked_at__isnull=True)
            .first()
        )
        if agent is None:
            raise AuthenticationFailed("Authentication failed.", code="authentication_failed")

        try:
            packing_slips, _skipped = verzamel_pakbonnen(
                tenant, pakbon_orders_voor_dag(tenant, datum)
            )
            if not packing_slips:
                registreer_print_run(tenant=tenant, agent=agent, datum=datum, aantal=0)
                leeg: HttpResponse = Response(status=status.HTTP_204_NO_CONTENT)
                return leeg
            pdf_response = generate_batch_packing_slip_pdf(
                packing_slips, paper_size=get_packbon_paper_size(tenant)
            )
        except Exception:
            logger.error(
                "Pakbonnen-PDF voor de print-agent kon niet worden gebouwd.",
                extra={"agent_id": agent.pk, "datum": datum.isoformat()},
            )
            onbeschikbaar: HttpResponse = Response(
                {"code": "pakbonnen_unavailable"},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
            return onbeschikbaar

        registreer_print_run(tenant=tenant, agent=agent, datum=datum, aantal=len(packing_slips))
        pdf_response["Content-Disposition"] = (
            f'attachment; filename="pakbonnen-{datum.isoformat()}.pdf"'
        )
        pdf_response["X-Pakbon-Aantal"] = str(len(packing_slips))
        return pdf_response

    def handle_exception(self, exc: Exception) -> Response:
        if isinstance(exc, AuthenticationFailed):
            response = super().handle_exception(exc)
            response.data = {"code": "authentication_failed"}
            return response
        if isinstance(exc, Throttled):
            return Response({"code": "throttled"}, status=status.HTTP_429_TOO_MANY_REQUESTS)
        if isinstance(exc, PermissionDenied):
            return Response({"code": "forbidden"}, status=status.HTTP_403_FORBIDDEN)
        if isinstance(exc, MethodNotAllowed):
            return Response(
                {"code": "method_not_allowed"},
                status=status.HTTP_405_METHOD_NOT_ALLOWED,
            )
        return super().handle_exception(exc)

    def finalize_response(
        self,
        request: Request,
        response: HttpResponse,
        *args: Any,
        **kwargs: Any,
    ) -> HttpResponse:
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        response["X-Content-Type-Options"] = "nosniff"
        return response

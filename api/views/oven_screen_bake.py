"""De ene schrijfroute van de ovenwekker: een afgeronde bak melden (ADR-0017).

Alleen HTTP en binding. Dezelfde credential, principal en permission als de
weekroute; een eigen IP-rem die elke poging telt, ook de mislukte. De regels
staan in ``production/services/gemelde_bak.py``.
"""

from __future__ import annotations

import logging
from typing import Any

from django.core.exceptions import ValidationError
from rest_framework import status
from rest_framework.exceptions import (
    AuthenticationFailed,
    MethodNotAllowed,
    ParseError,
    PermissionDenied,
    Throttled,
    UnsupportedMediaType,
)
from rest_framework.parsers import JSONParser
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.views import APIView

from accounts.axes_helpers import get_client_ip
from api.authentication.oven_screen import OvenScreenAuthentication
from api.serializers.oven_screen_bake import OvenScreenBakeSerializer
from api.views.oven_screen import OvenScreenPermission
from production.services.gemelde_bak import meld_bak

logger = logging.getLogger(__name__)


class OvenScreenBakeIPRateThrottle(SimpleRateThrottle):  # type: ignore[misc]
    """Blokkeer na zestig requests per minuut en bron-IP, ongeacht de methode.

    Zestig is ruim voor een bakochtend en voor het leegsturen van de wachtrij na
    een netwerkstoring, en klein genoeg om raden naar een credential te remmen.
    """

    scope = "oven_screen_bake"
    rate = "60/m"

    def get_ident(self, request: Request) -> str:
        """Echte client-IP achter Cloudflare en Caddy, zoals de pakbon-agent."""
        return get_client_ip(request._request)

    def get_cache_key(self, request: Request, view: Any) -> str | None:
        return str(self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)})


class OvenScreenBakeView(APIView):  # type: ignore[misc]
    """Neem exact een afgeronde bak aan; een herhaling verandert niets."""

    authentication_classes = [OvenScreenAuthentication]
    permission_classes = [OvenScreenPermission]
    throttle_classes = [OvenScreenBakeIPRateThrottle]
    parser_classes = [JSONParser]
    http_method_names = ["post"]

    def initial(self, request: Request, *args: Any, **kwargs: Any) -> None:
        """Teller vóór de credentialcheck, zodat ook foute secrets onder de rem vallen."""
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

    def post(self, request: Request) -> Response:
        serializer = OvenScreenBakeSerializer(data=request.data)
        if not serializer.is_valid():
            return Response({"code": "invalid_request"}, status=status.HTTP_400_BAD_REQUEST)
        velden = serializer.validated_data
        try:
            _bak, nieuw = meld_bak(
                request.tenant,
                product_id=velden["product_id"],
                aantal=velden["quantity"],
                afgerond_op=velden["completed_at"],
                bak_id=velden["bake_id"],
                device_id=request.user.device_id,
            )
        except ValidationError:
            return Response({"code": "invalid_request"}, status=status.HTTP_400_BAD_REQUEST)
        if nieuw:
            return Response({"code": "recorded"}, status=status.HTTP_201_CREATED)
        return Response({"code": "already_recorded"}, status=status.HTTP_200_OK)

    def handle_exception(self, exc: Exception) -> Response:
        if isinstance(exc, AuthenticationFailed):
            response = super().handle_exception(exc)
            response.data = {"code": "authentication_failed"}
            return response
        if isinstance(exc, PermissionDenied | Throttled):
            return Response({"code": "forbidden"}, status=status.HTTP_403_FORBIDDEN)
        if isinstance(exc, MethodNotAllowed):
            return Response(
                {"code": "method_not_allowed"}, status=status.HTTP_405_METHOD_NOT_ALLOWED
            )
        if isinstance(exc, ParseError | UnsupportedMediaType):
            return Response({"code": "invalid_request"}, status=status.HTTP_400_BAD_REQUEST)
        return super().handle_exception(exc)

    def finalize_response(
        self,
        request: Request,
        response: Response,
        *args: Any,
        **kwargs: Any,
    ) -> Response:
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        response["X-Content-Type-Options"] = "nosniff"
        return response

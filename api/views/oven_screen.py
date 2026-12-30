"""Dunne, read-only HTTP-laag voor het oven-screenweekmanifest."""

from __future__ import annotations

import logging
from typing import Any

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

from api.authentication.oven_screen import OvenScreenAuthentication, OvenScreenPrincipal
from api.serializers.oven_screen import (
    OvenScreenManifestSerializer,
    OvenScreenManifestV2Serializer,
    OvenScreenWeekQuerySerializer,
)
from production.services.oven_screen import build_oven_screen_manifest

logger = logging.getLogger(__name__)


class OvenScreenPermission(BasePermission):  # type: ignore[misc]
    """Laat uitsluitend de dedicated principal op zijn eigen hosttenant toe."""

    def has_permission(self, request: Request, view: Any) -> bool:
        principal = request.user
        tenant = getattr(request, "tenant", None)
        return (
            isinstance(principal, OvenScreenPrincipal)
            and tenant is not None
            and principal.tenant_id == tenant.pk
        )


class OvenScreenIPRateThrottle(SimpleRateThrottle):  # type: ignore[misc]
    """Blokkeer na dertig GET-requests per minuut en bron-IP."""

    scope = "oven_screen"
    rate = "30/m"

    def get_cache_key(self, request: Request, view: Any) -> str | None:
        if request.method != "GET":
            return None
        return str(self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)})


class OvenScreenWeekView(APIView):  # type: ignore[misc]
    """Authenticeer en lever exact één strikt manifest (versie 1, of 2 op verzoek)."""

    authentication_classes = [OvenScreenAuthentication]
    permission_classes = [OvenScreenPermission]
    throttle_classes = [OvenScreenIPRateThrottle]
    http_method_names = ["get"]

    def get(self, request: Request) -> Response:
        query = OvenScreenWeekQuerySerializer(data=request.query_params)
        if not query.is_valid():
            return Response({"code": "invalid_request"}, status=status.HTTP_400_BAD_REQUEST)
        versie = query.validated_data["schema_version"]
        try:
            manifest = build_oven_screen_manifest(tenant=request.tenant, schema_version=versie)
            contract = (
                OvenScreenManifestV2Serializer if versie == 2 else OvenScreenManifestSerializer
            )
            serializer = contract(data=manifest)
            serializer.is_valid(raise_exception=True)
        except Exception:
            logger.error(
                "Oven-screenmanifest kon niet veilig worden gebouwd.",
                extra={"device_id": request.user.device_id},
            )
            return Response(
                {"code": "planning_unavailable"},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
                content_type="application/json; charset=utf-8",
            )
        return Response(
            serializer.data,
            content_type="application/json; charset=utf-8",
        )

    def handle_exception(self, exc: Exception) -> Response:
        if isinstance(exc, AuthenticationFailed):
            response = super().handle_exception(exc)
            response.data = {"code": "authentication_failed"}
            return response
        if isinstance(exc, PermissionDenied | Throttled):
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
        response: Response,
        *args: Any,
        **kwargs: Any,
    ) -> Response:
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        response["X-Content-Type-Options"] = "nosniff"
        return response

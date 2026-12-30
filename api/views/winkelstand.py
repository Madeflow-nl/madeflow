"""Backoffice-API voor het scherm "Winkelvoorraad nu".

Alleen HTTP en binding: de querystring loopt via
``api/serializers/winkelstand.py``, de inhoud komt uit
``production/services/winkelscherm.py``. Alleen lezen.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from rest_framework.exceptions import NotFound
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from api.serializers.winkelstand import WinkelstandQuerySerializer
from core.models import TenantStaff
from core.permissions import RolePermission
from production.services.winkelscherm import winkelscherm

if TYPE_CHECKING:
    from rest_framework.request import Request


class WinkelstandView(APIView):  # type: ignore[misc]
    """De stand per brood van vandaag, voor elke ingelogde medewerker (ook de kassa)."""

    permission_classes = [IsAuthenticated, RolePermission]
    required_role = TenantStaff.ROLE_CASHIER

    def get(self, request: Request) -> Response:
        query = WinkelstandQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        tenant = request.tenant
        if not tenant.winkelvoorraad_aan:
            raise NotFound
        return Response(winkelscherm(tenant, query.validated_data.get("dag")))

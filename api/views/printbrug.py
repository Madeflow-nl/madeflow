"""Ingang van de printbrug (PLAN_BONPRINTERS C5b, ADR-0024 Regel 3).

``GET  /api/v1/printbrug/opdrachten/``: wachtende opdrachten, uitgeleend aan deze brug.
``POST /api/v1/printbrug/opdrachten/<id>/resultaat/``: geprint of mislukt, met printerstatus.

Eigen machinesleutel (``PrintBrugAuthentication``), tenantgebonden, IP-rem vóór de sleutelcheck
(zelfde opbouw als ``api/views/pakbon_print.py``). De bytes gaan base64 over de lijn.
"""

from __future__ import annotations

import base64
from typing import Any

from rest_framework import status
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.permissions import BasePermission
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.views import APIView

from accounts.axes_helpers import get_client_ip
from api.authentication.printbrug import PrintBrugAuthentication, PrintBrugPrincipal
from api.serializers.printbrug import PrintResultaatSerializer
from kassa.models_bonprinter import PrintBrug, PrintJob
from kassa.services.printbrug_opdrachten import haal_opdrachten, meld_resultaat


class PrintBrugPermission(BasePermission):  # type: ignore[misc]
    def has_permission(self, request: Request, view: Any) -> bool:
        tenant = getattr(request, "tenant", None)
        return (
            isinstance(request.user, PrintBrugPrincipal)
            and tenant is not None
            and request.user.tenant_id == tenant.pk
        )


class PrintBrugIPRateThrottle(SimpleRateThrottle):  # type: ignore[misc]
    """120 per minuut per bron-IP: twee bruggen die elke twee seconden vragen, plus marge."""

    scope = "printbrug"
    rate = "120/m"

    def get_ident(self, request: Request) -> str:
        return get_client_ip(request._request)

    def get_cache_key(self, request: Request, view: Any) -> str | None:
        return str(self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)})


class _PrintBrugView(APIView):  # type: ignore[misc]
    authentication_classes = [PrintBrugAuthentication]
    permission_classes = [PrintBrugPermission]
    throttle_classes = [PrintBrugIPRateThrottle]

    def initial(self, request: Request, *args: Any, **kwargs: Any) -> None:
        """Rem vóór de sleutelcheck, zodat ook foute sleutels onder de rem vallen."""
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

    def _brug(self, request: Request) -> PrintBrug:
        brug: PrintBrug | None = (
            PrintBrug.objects.for_tenant(request.tenant)
            .filter(pk=request.user.brug_id, revoked_at__isnull=True)
            .first()
        )
        if brug is None:
            raise AuthenticationFailed("Authentication failed.", code="authentication_failed")
        return brug


def _als_json(job: PrintJob) -> dict[str, Any]:
    printer = job.printer
    return {
        "id": job.pk,
        "soort": job.soort,
        "printer": {
            "id": printer.pk,
            "naam": printer.naam,
            "aansluiting": printer.aansluiting,
            "adres": printer.adres,
            "poort": printer.poort,
        },
        "inhoud": base64.b64encode(bytes(job.inhoud)).decode("ascii"),
    }


class PrintOpdrachtenView(_PrintBrugView):
    http_method_names = ["get"]

    def get(self, request: Request) -> Response:
        brug = self._brug(request)
        versie = str(request.headers.get("X-App-Versie", ""))
        jobs = haal_opdrachten(tenant=request.tenant, brug=brug, app_versie=versie)
        return Response({"opdrachten": [_als_json(job) for job in jobs]})


class PrintResultaatView(_PrintBrugView):
    http_method_names = ["post"]

    def post(self, request: Request, job_id: int) -> Response:
        brug = self._brug(request)
        serializer = PrintResultaatSerializer(data=request.data)
        if not serializer.is_valid():
            return Response({"errors": serializer.errors}, status=status.HTTP_400_BAD_REQUEST)
        data = serializer.validated_data
        job = meld_resultaat(
            tenant=request.tenant,
            brug=brug,
            job_id=job_id,
            geprint=data["geprint"],
            printerstatus=data["printerstatus"],
            melding=data["melding"],
        )
        if job is None:
            return Response({"code": "niet_van_deze_brug"}, status=status.HTTP_409_CONFLICT)
        return Response({"id": job.pk, "status": job.status})

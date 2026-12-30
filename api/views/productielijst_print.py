"""Dunne HTTP-laag: de productielijst van één tot drie dagen als PDF voor de print-agent.

Erft authenticatie, permission, IP-throttle, foutafhandeling en headers van
``PakbonPrintDagView``: dezelfde machinecredential, dezelfde begrenzing. Er is
geen run-registratie en geen bewaking; het vel is de stand van het moment van
ophalen (besluit 14 nov 2026).
"""

from __future__ import annotations

import logging

from django.http import HttpResponse
from rest_framework import status
from rest_framework.request import Request
from rest_framework.response import Response

from api.serializers.productielijst_print import ProductielijstPrintQuerySerializer
from api.views.pakbon_print import PakbonPrintDagView
from production.pdfs.productielijst_pdf import generate_productielijst_pdf
from production.services import get_production_context

logger = logging.getLogger(__name__)


class ProductielijstPrintView(PakbonPrintDagView):
    """Lever de productielijst als PDF (200), of 204 als er niets te bakken is."""

    def get(self, request: Request) -> HttpResponse:
        serializer = ProductielijstPrintQuerySerializer(data=request.query_params)
        if not serializer.is_valid():
            ongeldig: HttpResponse = Response(
                {"code": "invalid_query", "errors": serializer.errors},
                status=status.HTTP_400_BAD_REQUEST,
            )
            return ongeldig
        start, einde = serializer.periode()
        tenant = request.tenant

        try:
            context = get_production_context(tenant, start, einde)
            if context.grand_total.total <= 0:
                leeg: HttpResponse = Response(status=status.HTTP_204_NO_CONTENT)
                return leeg
            pdf = generate_productielijst_pdf(context, tenant)
        except Exception:
            logger.error(
                "Productielijst-PDF voor de print-agent kon niet worden gebouwd.",
                extra={"start": start.isoformat(), "einde": einde.isoformat()},
            )
            onbeschikbaar: HttpResponse = Response(
                {"code": "productielijst_unavailable"},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
            return onbeschikbaar

        response = HttpResponse(pdf, content_type="application/pdf")
        response["Content-Disposition"] = (
            f'attachment; filename="productielijst-{start.isoformat()}-{einde.isoformat()}.pdf"'
        )
        return response

"""Dunne HTTP-laag van de websitesleutel (scope ``boekingsdag.dichtzetten``).

De grens (noodschakelaar, remmen, sleutel, scope) zit in ``agent_base``; de regels in
``api/services/agent_boekingsdag.py``.
"""

from __future__ import annotations

from rest_framework.exceptions import ValidationError
from rest_framework.request import Request
from rest_framework.response import Response

from accounts.axes_helpers import get_client_ip
from api.models import AgentScope
from api.serializers.agent_boekingsdag import (
    AgentBoekingsdagDichtSerializer,
    AgentBoekingsdagenSerializer,
)
from api.services.agent_boekingsdag import BoekingsdagFout, bezette_dagen, dichtzetten
from api.views.agent_base import AgentAPIView

GEEN_CACHE = {"Cache-Control": "no-store"}


def _fout(exc: BoekingsdagFout) -> Response:
    body = {"fout": str(exc)}
    if exc.reden:
        body["reden"] = exc.reden
    return Response(body, status=exc.status, headers=GEEN_CACHE)


class AgentBoekingsdagenView(AgentAPIView):
    """Welke dagen van een boekingsproduct vol of dicht zijn."""

    http_method_names = ["get"]
    agent_scope = AgentScope.BOEKINGSDAG_DICHT
    agent_tool = "boekingsdagen_lezen"

    def get(self, request: Request) -> Response:
        invoer = AgentBoekingsdagenSerializer(data=request.query_params)
        if not invoer.is_valid():
            raise ValidationError(invoer.errors)
        try:
            body = bezette_dagen(request.auth, **invoer.validated_data)
        except BoekingsdagFout as exc:
            return _fout(exc)
        self.agent_ids = [invoer.validated_data["product_id"]]
        return Response(body, headers=GEEN_CACHE)


class AgentBoekingsdagDichtView(AgentAPIView):
    """Een vrije dag van een boekingsproduct dichtzetten: 200 = van jou, 409 = al bezet."""

    http_method_names = ["post"]
    agent_scope = AgentScope.BOEKINGSDAG_DICHT
    agent_schrijft = True
    agent_tool = "boekingsdag_dicht"

    def post(self, request: Request) -> Response:
        invoer = AgentBoekingsdagDichtSerializer(data=request.data)
        if not invoer.is_valid():
            raise ValidationError(invoer.errors)
        try:
            uit = dichtzetten(
                request.auth, ip=get_client_ip(request._request), **invoer.validated_data
            )
        except BoekingsdagFout as exc:
            return _fout(exc)
        self.agent_ids = [uit.product_id]
        return Response(
            {"product_id": uit.product_id, "datum": uit.datum.isoformat(), "dicht": True},
            headers=GEEN_CACHE,
        )

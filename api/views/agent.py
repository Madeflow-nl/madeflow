"""Dunne HTTP-laag van de agent-ingang (ADR-0018). De grens zit in ``agent_base``."""

from __future__ import annotations

from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.request import Request
from rest_framework.response import Response

from api.authentication.agent_token import AgentPrincipal
from api.models import AgentScope
from api.serializers.agent import (
    AgentVoorstelSerializer,
    AgentZoekBestellingenSerializer,
    AgentZoekProductenSerializer,
)
from api.services.agent_actie import markeer_klanttekst
from api.services.agent_lezen import lees_bestelling, zoek_bestellingen, zoek_producten
from api.views.agent_base import AgentAPIView
from orders.services.agent_wijziging import VoorstelFout, maak_voorstel, voer_uit
from orders.services.capacity_error import CapacityError, bakker_tekst, capacity_problems_payload

GEEN_CACHE = {"Cache-Control": "no-store"}


class AgentPingView(AgentAPIView):
    """Controle voor een client: werkt de sleutel, bij welke bakkerij en met welke rechten."""

    http_method_names = ["get"]
    agent_scope = None
    agent_tool = "ping"

    def get(self, request: Request) -> Response:
        principal: AgentPrincipal = request.user
        return Response(
            {
                "bakkerij": request.tenant.name,
                "sleutel": principal.label,
                "rechten": list(principal.scopes),
            },
            headers=GEEN_CACHE,
        )


class AgentBestellingenView(AgentAPIView):
    """Bestellingen zoeken op nummer of naam en datum."""

    http_method_names = ["get"]
    agent_scope = AgentScope.BESTELLINGEN_LEZEN
    agent_tool = "bestellingen_zoeken"

    def get(self, request: Request) -> Response:
        invoer = AgentZoekBestellingenSerializer(data=request.query_params)
        if not invoer.is_valid():
            raise ValidationError(invoer.errors)
        resultaten = zoek_bestellingen(request.tenant, **invoer.validated_data)
        self.agent_ids = [b["id"] for b in resultaten]
        return Response({"bestellingen": resultaten}, headers=GEEN_CACHE)


class AgentBestellingView(AgentAPIView):
    """Eén bestelling met regels; klanttekst apart."""

    http_method_names = ["get"]
    agent_scope = AgentScope.BESTELLINGEN_LEZEN
    agent_tool = "bestelling_lezen"

    def get(self, request: Request, bestelnummer: str) -> Response:
        bestelling = lees_bestelling(request.tenant, bestelnummer[:40])
        if bestelling is None:
            raise NotFound()
        self.agent_ids = [bestelling["id"]]
        if any(bestelling.get("klanttekst", {}).values()):
            markeer_klanttekst(request.auth.pk)
        return Response(bestelling, headers=GEEN_CACHE)


class AgentProductenView(AgentAPIView):
    """Bestelbare producten met prijs."""

    http_method_names = ["get"]
    agent_scope = AgentScope.BESTELLINGEN_LEZEN
    agent_tool = "producten_zoeken"

    def get(self, request: Request) -> Response:
        invoer = AgentZoekProductenSerializer(data=request.query_params)
        if not invoer.is_valid():
            raise ValidationError(invoer.errors)
        return Response(
            {"producten": zoek_producten(request.tenant, **invoer.validated_data)},
            headers=GEEN_CACHE,
        )


def _fout(status: int, melding: str, **extra: object) -> Response:
    return Response({"fout": melding, **extra}, status=status, headers=GEEN_CACHE)


class AgentVoorstelView(AgentAPIView):
    """Leg een wijziging vast zonder iets aan de bestelling te veranderen."""

    http_method_names = ["post"]
    agent_scope = AgentScope.BESTELLINGEN_REGELS
    agent_schrijft = True
    agent_tool = "voorstel"

    def post(self, request: Request) -> Response:
        invoer = AgentVoorstelSerializer(data=request.data)
        if not invoer.is_valid():
            raise ValidationError(invoer.errors)
        try:
            voorstel = maak_voorstel(
                tenant=request.tenant, token=request.auth, **invoer.validated_data
            )
        except VoorstelFout as exc:
            return _fout(exc.status, str(exc))
        self.agent_ids = [voorstel["voorstel_id"]]
        return Response(voorstel, status=201, headers=GEEN_CACHE)


class AgentVoorstelUitvoerenView(AgentAPIView):
    """Voer een voorstel eenmalig uit. De client hoort dit nooit zonder mens te doen."""

    http_method_names = ["post"]
    agent_scope = AgentScope.BESTELLINGEN_REGELS
    agent_schrijft = True
    agent_tool = "voorstel_uitvoeren"

    def post(self, request: Request, voorstel_id: int) -> Response:
        self.agent_ids = [voorstel_id]
        try:
            resultaat = voer_uit(tenant=request.tenant, token=request.auth, voorstel_id=voorstel_id)
        except VoorstelFout as exc:
            return _fout(exc.status, str(exc))
        except CapacityError as exc:
            return _fout(
                409,
                bakker_tekst(exc),
                capaciteit=True,
                problemen=capacity_problems_payload(exc.problems),
            )
        except ValueError as exc:
            return _fout(400, str(exc))
        return Response(resultaat, headers=GEEN_CACHE)

"""Routes van de brede agent-sleutel (ADR-0019): één ingang voor lezen, één voor acties, één om een
bevestigd voorstel uit te voeren. Elke schrijfactie loopt door ``agent_actie`` (rode lijst,
ontgrendeling, klanttekst-rem, logboek); de domeinen staan in ``api/agent_domeinen``.
"""

from __future__ import annotations

from typing import Any

from rest_framework.request import Request
from rest_framework.response import Response

from accounts.axes_helpers import get_client_ip
from api import agent_domeinen
from api.models import AgentScope
from api.serializers.agent import AgentBeheerActieSerializer, AgentBeheerLeesSerializer
from api.services import agent_actie, agent_lezen_beheer
from api.services.agent_actie import ActieFout
from api.services.agent_logboek import LogboekFout
from api.services.rode_lijst import RodeLijstFout
from api.views.agent_base import AgentAPIView

GEEN_CACHE = {"Cache-Control": "no-store"}
agent_domeinen.laad()


def _fout(status: int, melding: str) -> Response:
    return Response({"fout": melding}, status=status, headers=GEEN_CACHE)


class AgentBeheerLeesView(AgentAPIView):
    """POST ``{"tool": ..., "params": {...}}``: lezen via een geregistreerde leestool."""

    http_method_names = ["post"]
    agent_scope = AgentScope.BEHEER
    agent_tool = "beheer_lees"

    def post(self, request: Request) -> Response:
        invoer = AgentBeheerLeesSerializer(data=request.data)
        if not invoer.is_valid():
            return _fout(400, "Geef een tool en params.")
        tool: str = invoer.validated_data["tool"]
        params: dict[str, Any] = invoer.validated_data["params"]
        try:
            lezer, uitkomst = agent_lezen_beheer.lees(request.tenant, tool, params)
        except agent_lezen_beheer.LeesFout as exc:
            return _fout(exc.status, str(exc))
        if lezer.bevat_klanttekst and uitkomst.get("klanttekst"):
            agent_actie.markeer_klanttekst(request.auth.pk)
        return Response(uitkomst, headers=GEEN_CACHE)


class AgentBeheerActieView(AgentAPIView):
    """POST ``{"tool": ..., "params": {...}}``: groen direct, oranje-plus of rem als voorstel."""

    http_method_names = ["post"]
    agent_scope = AgentScope.BEHEER
    agent_schrijft = True
    agent_tool = "beheer_actie"

    def post(self, request: Request) -> Response:
        invoer = AgentBeheerActieSerializer(data=request.data)
        if not invoer.is_valid():
            return _fout(400, "Geef een tool en params.")
        try:
            uitkomst = agent_actie.voer_uit(
                request.auth,
                invoer.validated_data["tool"],
                invoer.validated_data["params"],
                get_client_ip(request._request),
            )
        except RodeLijstFout as exc:
            return _fout(403, str(exc))
        except ActieFout as exc:
            return _fout(exc.status, str(exc))
        except LogboekFout:
            return _fout(
                400, "De wijziging bevat persoonsgegevens en kan niet via een AI-assistent."
            )
        return Response(uitkomst, status=200 if uitkomst["uitgevoerd"] else 202, headers=GEEN_CACHE)


class AgentBeheerUitvoerenView(AgentAPIView):
    """Voer een bevestigd brede voorstel uit. De client doet dit nooit zonder mens."""

    http_method_names = ["post"]
    agent_scope = AgentScope.BEHEER
    agent_schrijft = True
    agent_tool = "beheer_uitvoeren"

    def post(self, request: Request, voorstel_id: int) -> Response:
        self.agent_ids = [voorstel_id]
        try:
            uitkomst = agent_actie.voer_voorstel_uit(
                request.auth, voorstel_id, get_client_ip(request._request)
            )
        except RodeLijstFout as exc:
            return _fout(403, str(exc))
        except ActieFout as exc:
            return _fout(exc.status, str(exc))
        return Response(uitkomst, headers=GEEN_CACHE)

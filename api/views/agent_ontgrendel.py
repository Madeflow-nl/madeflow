"""Route om een sleutel met scope ``beheer`` voor een dag te ontgrendelen (ADR-0019 Regel 3)."""

from __future__ import annotations

from rest_framework.exceptions import Throttled
from rest_framework.request import Request
from rest_framework.response import Response

from accounts.axes_helpers import get_client_ip
from api.serializers.agent import AgentOntgrendelSerializer
from api.services.agent_ontgrendel import OntgrendelFout, ontgrendel
from api.views.agent_base import AgentAPIView, AgentOntgrendelThrottle

GEEN_CACHE = {"Cache-Control": "no-store"}


class AgentOntgrendelView(AgentAPIView):
    """POST ``{"code": "123456"}``; de code wordt nooit gelogd of teruggegeven."""

    http_method_names = ["post"]
    agent_scope = None  # werkt juist als de sleutel op slot zit; de service eist ``beheer``
    agent_schrijft = True
    agent_tool = "ontgrendel"

    def post(self, request: Request) -> Response:
        rem = AgentOntgrendelThrottle()
        if not rem.allow_request(request, self):
            raise Throttled(wait=rem.wait())
        invoer = AgentOntgrendelSerializer(data=request.data)
        if not invoer.is_valid():
            return Response({"fout": "Geef de zes cijfers uit je authenticator."}, status=400)
        try:
            periode = ontgrendel(
                request.auth, invoer.validated_data["code"], get_client_ip(request._request)
            )
        except OntgrendelFout as exc:
            return Response({"fout": str(exc)}, status=403, headers=GEEN_CACHE)
        return Response({"ontgrendeld_tot": periode.tot.isoformat()}, headers=GEEN_CACHE)

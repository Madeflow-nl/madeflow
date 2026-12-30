"""Dunne HTTP-laag van de inkoop-tools (ADR-0019 Regel 8). De grens zit in ``agent_base``."""

from __future__ import annotations

from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.request import Request
from rest_framework.response import Response

from accounts.axes_helpers import get_client_ip
from api.models import AgentScope
from api.serializers.agent_inkoop import (
    AgentBevestigSerializer,
    AgentBonSerializer,
    AgentHandmatigSerializer,
    AgentRegelKoppelSerializer,
    AgentZoekIngredientenSerializer,
    AgentZoekLeveringenSerializer,
)
from api.services.agent_inkoop_lezen import lees_levering, zoek_ingredienten, zoek_leveringen
from api.services.agent_inkoop_schrijven import (
    InkoopFout,
    bon_aanbieden,
    levering_annuleren,
    levering_bevestigen,
    levering_handmatig,
    levering_herlezen,
    regel_koppelen,
)
from api.views.agent_base import AgentAPIView

GEEN_CACHE = {"Cache-Control": "no-store"}


class AgentLeveringenView(AgentAPIView):
    """Leveringen zoeken op leverancier, datum en status."""

    http_method_names = ["get"]
    agent_scope = AgentScope.INKOOP_LEZEN
    agent_tool = "leveringen_zoeken"

    def get(self, request: Request) -> Response:
        invoer = AgentZoekLeveringenSerializer(data=request.query_params)
        if not invoer.is_valid():
            raise ValidationError(invoer.errors)
        resultaten = zoek_leveringen(request.tenant, **invoer.validated_data)
        self.agent_ids = [lev["id"] for lev in resultaten]
        return Response({"leveringen": resultaten}, headers=GEEN_CACHE)


class AgentLeveringView(AgentAPIView):
    """Eén levering met regels."""

    http_method_names = ["get"]
    agent_scope = AgentScope.INKOOP_LEZEN
    agent_tool = "levering_lezen"

    def get(self, request: Request, levering_id: int) -> Response:
        levering = lees_levering(request.tenant, levering_id)
        if levering is None:
            raise NotFound()
        self.agent_ids = [levering["id"]]
        return Response(levering, headers=GEEN_CACHE)


class AgentIngredientenView(AgentAPIView):
    """Actieve ingrediënten op naam, om een regel te koppelen."""

    http_method_names = ["get"]
    agent_scope = AgentScope.INKOOP_LEZEN
    agent_tool = "ingredienten_zoeken"

    def get(self, request: Request) -> Response:
        invoer = AgentZoekIngredientenSerializer(data=request.query_params)
        if not invoer.is_valid():
            raise ValidationError(invoer.errors)
        resultaten = zoek_ingredienten(request.tenant, invoer.validated_data["tekst"])
        return Response({"ingredienten": resultaten}, headers=GEEN_CACHE)


def _fout(exc: InkoopFout) -> Response:
    body: dict[str, object] = {"fout": str(exc)}
    if exc.redenen:
        body["redenen"] = exc.redenen
    return Response(body, status=exc.status, headers=GEEN_CACHE)


class AgentBonView(AgentAPIView):
    """Een PDF van een bon aanbieden (multipart, veld ``foto``); maakt een concept-levering."""

    http_method_names = ["post"]
    agent_scope = AgentScope.INKOOP_SCHRIJVEN
    agent_schrijft = True
    agent_tool = "bon_aanbieden"

    def post(self, request: Request) -> Response:
        invoer = AgentBonSerializer(data={"foto": request.FILES.get("foto")})
        if not invoer.is_valid():
            raise ValidationError(invoer.errors)
        levering = bon_aanbieden(
            request.auth, invoer.validated_data["foto"], get_client_ip(request._request)
        )
        self.agent_ids = [levering.pk]
        return Response(
            {"id": levering.pk, "status": levering.status}, status=201, headers=GEEN_CACHE
        )


class _AgentLeveringActieView(AgentAPIView):
    http_method_names = ["post"]
    agent_scope = AgentScope.INKOOP_SCHRIJVEN
    agent_schrijft = True

    def actie(self, request: Request, levering_id: int) -> Response:
        uitvoeren = (
            levering_herlezen if self.agent_tool == "levering_herlezen" else levering_annuleren
        )
        try:
            levering = uitvoeren(request.auth, levering_id, get_client_ip(request._request))
        except InkoopFout as exc:
            return _fout(exc)
        self.agent_ids = [levering.pk]
        return Response({"id": levering.pk, "status": levering.status}, headers=GEEN_CACHE)


class AgentHerleesView(_AgentLeveringActieView):
    """De bon van een niet-bevestigde levering opnieuw laten lezen."""

    agent_tool = "levering_herlezen"

    def post(self, request: Request, levering_id: int) -> Response:
        return self.actie(request, levering_id)


class AgentAnnuleerView(_AgentLeveringActieView):
    """Een concept-levering annuleren."""

    agent_tool = "levering_annuleren"

    def post(self, request: Request, levering_id: int) -> Response:
        return self.actie(request, levering_id)


class _AgentInkoopSchrijfView(AgentAPIView):
    http_method_names = ["post"]
    agent_scope = AgentScope.INKOOP_SCHRIJVEN
    agent_schrijft = True


class AgentRegelKoppelView(_AgentInkoopSchrijfView):
    """Een regel van een concept aan een ingrediënt koppelen; het antwoord geeft het netto."""

    agent_tool = "regel_koppelen"

    def post(self, request: Request, levering_id: int, regel_id: int) -> Response:
        invoer = AgentRegelKoppelSerializer(data=request.data)
        if not invoer.is_valid():
            raise ValidationError(invoer.errors)
        try:
            regel = regel_koppelen(
                request.auth,
                levering_id,
                regel_id,
                ip=get_client_ip(request._request),
                **invoer.validated_data,
            )
        except InkoopFout as exc:
            return _fout(exc)
        self.agent_ids = [levering_id, regel.pk]
        netto = str(regel.netto_gewicht_g) if regel.netto_gewicht_g is not None else None
        return Response(
            {"id": regel.pk, "ingredient_id": regel.ingredient_id, "netto_gewicht_g": netto},
            headers=GEEN_CACHE,
        )


class AgentHandmatigView(_AgentInkoopSchrijfView):
    """Een levering zonder bon invoeren; wordt een concept."""

    agent_tool = "levering_handmatig"

    def post(self, request: Request) -> Response:
        invoer = AgentHandmatigSerializer(data=request.data)
        if not invoer.is_valid():
            raise ValidationError(invoer.errors)
        try:
            levering = levering_handmatig(
                request.auth,
                leverancier=invoer.validated_data["leverancier"],
                leveringsdatum=invoer.validated_data["leveringsdatum"],
                regels=invoer.regels_als_invoer(),
                ip=get_client_ip(request._request),
            )
        except InkoopFout as exc:
            return _fout(exc)
        self.agent_ids = [levering.pk]
        return Response(
            {"id": levering.pk, "status": levering.status}, status=201, headers=GEEN_CACHE
        )


class AgentBevestigView(_AgentInkoopSchrijfView):
    """Een concept bevestigen met het verwachte netto per regel (grens 1-4, nooit toch)."""

    agent_tool = "levering_bevestigen"

    def post(self, request: Request, levering_id: int) -> Response:
        invoer = AgentBevestigSerializer(data=request.data)
        if not invoer.is_valid():
            raise ValidationError(invoer.errors)
        try:
            levering = levering_bevestigen(
                request.auth, levering_id, invoer.als_dict(), get_client_ip(request._request)
            )
        except InkoopFout as exc:
            return _fout(exc)
        self.agent_ids = [levering.pk]
        return Response({"id": levering.pk, "status": levering.status}, headers=GEEN_CACHE)

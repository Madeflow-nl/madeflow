"""Eén doorgang voor elke brede schrijfactie van een AI-assistent (ADR-0019 Regel 4).

Een domein registreert per tool een ``Handler``: de kleur (groen of oranje-plus) en een functie
``bereid(tenant, params)`` die de actie voorbereidt zonder iets te wijzigen: welk object, de
toestand ervoor en erna, en een ``uitvoer``-functie die de bestaande domeinservice aanroept.

``voer_uit`` doet dan: rode lijst toetsen, ontgrendeling eisen, kleur en klanttekst-rem bepalen,
en óf direct uitvoeren (groen) óf een voorstel maken (oranje-plus of rem). Elke uitkomst is een
regel in het logboek met ``voor`` en ``na``. ``voer_voorstel_uit`` voert een bevestigd voorstel uit
als de toestand intussen niet veranderde.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from typing import Any

from django.db import transaction
from django.utils import timezone

from api.models import AgentBeheerVoorstel, AgentLogboek, AgentOntgrendeling, AgentToken
from api.services import agent_alarm, agent_logboek, agent_ontgrendel
from api.services.rode_lijst import RodeLijstFout, is_rood
from core.models import Tenant

REM_DUUR = timedelta(minutes=30)
VOORSTEL_DUUR = timedelta(minutes=10)
ALARM_PER_UUR = 30


class Kleur(StrEnum):
    GROEN = "groen"
    ORANJE_PLUS = "oranje_plus"


class ActieFout(Exception):
    """De actie kan niet; ``status`` is de HTTP-status voor de view."""

    def __init__(self, melding: str, status: int = 400) -> None:
        super().__init__(melding)
        self.status = status


@dataclass(frozen=True)
class Voorbereid:
    """Wat een handler teruggeeft. ``uitvoer`` wijzigt pas als hij wordt aangeroepen."""

    object_type: str  # "app_label.ModelNaam", getoetst tegen de rode lijst
    object_id: str
    voor: dict[str, Any]
    na: dict[str, Any]
    uitvoer: Callable[[], None]
    zin: str = ""  # bakkerstaal voor het logboekscherm


@dataclass(frozen=True)
class Handler:
    """``terug(voor, object_id)`` geeft de params om ``voor`` te herstellen; zonder ``terug`` geen
    knop "Zet terug" voor deze tool."""

    domein: str
    kleur: Kleur
    bereid: Callable[[Tenant, dict[str, Any]], Voorbereid]
    terug: Callable[[dict[str, Any], str], dict[str, Any]] | None = None


REGISTER: dict[str, Handler] = {}


def registreer(tool: str, handler: Handler) -> None:
    REGISTER[tool] = handler


def _versie(voorbereid: Voorbereid) -> str:
    tekst = json.dumps(voorbereid.voor, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(
        f"{voorbereid.object_type}:{voorbereid.object_id}:{tekst}".encode()
    ).hexdigest()


def rem_actief(ontgrendeling: AgentOntgrendeling) -> bool:
    gelezen = ontgrendeling.klanttekst_gelezen_op
    return gelezen is not None and timezone.now() - gelezen < REM_DUUR


def markeer_klanttekst(token_id: int) -> None:
    """Zet de klanttekst-rem aan voor de lopende ontgrendeling van deze sleutel (Regel 5).

    Zit de sleutel op slot, dan onthoudt ``agent_ontgrendel`` het lezen, zodat een ontgrendeling
    kort daarna met de rem begint.
    """
    # audit: geen gebruikersactie - interne markering; het lezen staat in het oproeplog
    agent_ontgrendel.onthoud_klanttekst(token_id)
    # tenant-unscoped: token_id komt van de geauthenticeerde sleutel, die aan één tenant hangt
    AgentOntgrendeling.objects.filter(
        token_id=token_id, van__lte=timezone.now(), tot__gt=timezone.now()
    ).update(klanttekst_gelezen_op=timezone.now())


def _regel(
    token: AgentToken,
    tool: str,
    domein: str,
    uitkomst: str,
    *,
    ontgrendeling: AgentOntgrendeling | None = None,
    voorbereid: Voorbereid | None = None,
    ip: str | None = None,
    voorstel_id: int | None = None,
    extra: dict[str, Any] | None = None,
) -> AgentLogboek:
    na = dict(voorbereid.na) if voorbereid else None
    if voorbereid and voorbereid.zin:
        na = {**(na or {}), "_zin": voorbereid.zin}
    return agent_logboek.schrijf(
        token.tenant,
        agent_logboek.Regel(
            tool=tool,
            domein=domein,
            uitkomst=uitkomst,
            sleutel_id=token.pk,
            sleutel_label=token.label,
            maker_id=token.uitgegeven_door_id,
            ontgrendel_id=ontgrendeling.pk if ontgrendeling else None,
            ip=ip,
            object_type=voorbereid.object_type if voorbereid else "",
            object_id=voorbereid.object_id if voorbereid else "",
            voor=voorbereid.voor if voorbereid else None,
            na=na,
            voorstel_id=voorstel_id,
            extra=extra or {},
        ),
    )


def _bereid(
    token: AgentToken, tool: str, params: dict[str, Any], ip: str | None
) -> tuple[Handler, Voorbereid, AgentOntgrendeling]:
    handler = REGISTER.get(tool)
    if handler is None:
        raise ActieFout("Onbekende actie.", 404)
    ontgrendeling = agent_ontgrendel.actieve(token.pk)
    if ontgrendeling is None:
        raise ActieFout("Sleutel op slot: ontgrendel eerst met een code.", 403)
    voorbereid = handler.bereid(token.tenant, params)
    if is_rood(voorbereid.object_type):
        _regel(
            token,
            tool,
            handler.domein,
            AgentLogboek.Uitkomst.RODE_LIJST,
            ontgrendeling=ontgrendeling,
            ip=ip,
            extra={"object_type": voorbereid.object_type},
        )
        agent_alarm.alarm(
            token.tenant,
            "rode_lijst",
            {"tool": tool},
            sleutel_id=token.pk,
            sleutel_label=token.label,
        )
        raise RodeLijstFout("Dit staat op de rode lijst en kan niet via een AI-assistent.")
    return handler, voorbereid, ontgrendeling


def _uitvoeren(
    token: AgentToken,
    tool: str,
    handler: Handler,
    voorbereid: Voorbereid,
    ontgrendeling: AgentOntgrendeling,
    ip: str | None,
    voorstel_id: int | None = None,
) -> AgentLogboek:
    # Eerst de privacycheck van het logboek, zodat er nooit iets gebeurt (zoals een mail) dat
    # daarna niet gelogd kan worden.
    agent_logboek.controleer_privacy(voorbereid.voor)
    agent_logboek.controleer_privacy(voorbereid.na)
    try:
        with transaction.atomic():
            voorbereid.uitvoer()
            regel = _regel(
                token,
                tool,
                handler.domein,
                AgentLogboek.Uitkomst.GELUKT,
                ontgrendeling=ontgrendeling,
                voorbereid=voorbereid,
                ip=ip,
                voorstel_id=voorstel_id,
            )
    except Exception as exc:
        _regel(
            token,
            tool,
            handler.domein,
            AgentLogboek.Uitkomst.FOUT,
            ontgrendeling=ontgrendeling,
            ip=ip,
            voorstel_id=voorstel_id,
            extra={"fout": type(exc).__name__},
        )
        raise
    _bewaak_tempo(token)
    return regel


def _bewaak_tempo(token: AgentToken) -> None:
    sinds = timezone.now() - timedelta(hours=1)
    aantal = (
        AgentLogboek.objects.filter(
            tenant=token.tenant,
            sleutel_id=token.pk,
            uitkomst=AgentLogboek.Uitkomst.GELUKT,
            tijd__gte=sinds,
        )
        .exclude(domein="beveiliging")
        .count()
    )
    if aantal == ALARM_PER_UUR + 1:
        agent_alarm.alarm(
            token.tenant,
            "veel_wijzigingen",
            {"aantal_uur": aantal},
            sleutel_id=token.pk,
            sleutel_label=token.label,
        )


def voer_uit(
    token: AgentToken, tool: str, params: dict[str, Any], ip: str | None
) -> dict[str, Any]:
    """Voer een brede actie uit, of maak een voorstel als bevestiging nodig is."""
    # audit: geen gebruikersactie - elke uitkomst staat als regel in het agent-logboek
    handler, voorbereid, ontgrendeling = _bereid(token, tool, params, ip)
    reden = ""
    if handler.kleur == Kleur.ORANJE_PLUS:
        reden = "oranje_plus"
    elif rem_actief(ontgrendeling):
        reden = "klanttekst_rem"
    if reden:
        agent_logboek.controleer_privacy(voorbereid.na)
        voorstel = AgentBeheerVoorstel.objects.create(
            tenant=token.tenant,
            token=token,
            tool=tool,
            params=params,
            versie=_versie(voorbereid),
            reden=reden,
            verloopt_op=timezone.now() + VOORSTEL_DUUR,
        )
        _regel(
            token,
            tool,
            handler.domein,
            AgentLogboek.Uitkomst.VOORGESTELD,
            ontgrendeling=ontgrendeling,
            voorbereid=voorbereid,
            ip=ip,
            voorstel_id=voorstel.pk,
            extra={"reden": reden},
        )
        return {
            "uitgevoerd": False,
            "voorstel_id": voorstel.pk,
            "reden": reden,
            "voor": voorbereid.voor,
            "na": voorbereid.na,
            "zin": voorbereid.zin,
        }
    regel = _uitvoeren(token, tool, handler, voorbereid, ontgrendeling, ip)
    return {
        "uitgevoerd": True,
        "logregel": regel.volgnummer,
        "voor": voorbereid.voor,
        "na": voorbereid.na,
        "zin": voorbereid.zin,
    }


def voer_voorstel_uit(token: AgentToken, voorstel_id: int, ip: str | None) -> dict[str, Any]:
    """Voer een bevestigd voorstel uit: eenmalig, 10 minuten, zelfde sleutel en versie."""
    # audit: geen gebruikersactie - elke uitkomst staat als regel in het agent-logboek
    with transaction.atomic():
        voorstel = (
            AgentBeheerVoorstel.objects.select_for_update()
            .filter(pk=voorstel_id, tenant=token.tenant)
            .first()
        )
        if voorstel is None:
            raise ActieFout("Onbekend voorstel.", 404)
        if voorstel.token_id != token.pk:
            raise ActieFout("Dit voorstel hoort bij een andere sleutel.", 403)
        if voorstel.gebruikt_op is not None:
            raise ActieFout("Dit voorstel is al gebruikt.", 409)
        if voorstel.verloopt_op <= timezone.now():
            raise ActieFout("Dit voorstel is verlopen; maak een nieuw.", 410)
        handler, voorbereid, ontgrendeling = _bereid(token, voorstel.tool, voorstel.params, ip)
        if _versie(voorbereid) != voorstel.versie:
            raise ActieFout("Er is intussen iets veranderd; maak een nieuw voorstel.", 409)
        voorstel.gebruikt_op = timezone.now()
        voorstel.save(update_fields=["gebruikt_op"])
    regel = _uitvoeren(token, voorstel.tool, handler, voorbereid, ontgrendeling, ip, voorstel.pk)
    return {
        "uitgevoerd": True,
        "logregel": regel.volgnummer,
        "voor": voorbereid.voor,
        "na": voorbereid.na,
        "zin": voorbereid.zin,
    }

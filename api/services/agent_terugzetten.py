"""Het logboek leesbaar voor de eigenaar, "Zet terug" en vrijgeven na een alarm (ADR-0019).

``pagina`` levert de regels in bakkerstaal (50 per pagina, nieuwste eerst, zonder de nachtelijke
anker- en controleregels). ``zet_terug`` herstelt de toestand van vóór een agent-actie via dezelfde
domeinhandler, maar alleen als het object sindsdien niet door iemand anders is gewijzigd; anders
volgt een weigering met het verschil (besluit 2a). Terugzetten is zelf een nieuwe logboekregel met
``terugzetting_van``; er wordt nooit iets overschreven.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from django.contrib.auth.models import AbstractBaseUser
from django.core.paginator import Page, Paginator
from django.db import transaction
from django.utils import timezone

from api.models import AgentLogboek, AgentLogboekAnker, AgentToken
from api.services import agent_actie, agent_logboek
from core.models import Tenant
from core.services.activity_log import log_activity

PER_PAGINA = 50
VERBORGEN_TOOLS = ("anker", "controle")
TOOLNAMEN = {
    "ontgrendel": "Sleutel ontgrendeld",
    "alarm": "Alarm",
    "vrijgeven": "Sleutels vrijgegeven",
}
BADGES = {
    "gelukt": ("Gelukt", "success"),
    "voorgesteld": ("Voorgesteld, niet uitgevoerd", "neutral"),
    "geweigerd": ("Geweigerd", "warning"),
    "rode_lijst": ("Geweigerd: rode lijst", "danger"),
    "fout": ("Fout", "danger"),
    "info": ("Gebeurtenis", "neutral"),
}


@dataclass
class Rij:
    volgnummer: int
    tijd: Any
    zin: str
    badge: str
    badge_soort: str
    sleutel: str
    domein: str
    wijzigingen: list[tuple[str, Any, Any]] = field(default_factory=list)
    kan_terugzetten: bool = False
    teruggezet: bool = False


@dataclass(frozen=True)
class Terugzet:
    gelukt: bool
    melding: str
    verschil: list[tuple[str, Any, Any]] = field(default_factory=list)


class TerugzetFout(Exception):
    pass


def _schoon(waarden: dict[str, Any] | None) -> dict[str, Any]:
    return {k: v for k, v in (waarden or {}).items() if not k.startswith("_")}


def _wijzigingen(
    voor: dict[str, Any] | None, na: dict[str, Any] | None
) -> list[tuple[str, Any, Any]]:
    oud, nieuw = _schoon(voor), _schoon(na)
    return [
        (k, oud.get(k), nieuw.get(k))
        for k in sorted(set(oud) | set(nieuw))
        if oud.get(k) != nieuw.get(k)
    ]


def _zin(regel: AgentLogboek) -> str:
    na = regel.na or {}
    if na.get("_zin"):
        return str(na["_zin"])
    if regel.tool == "alarm":
        return f"Alarm: {na.get('soort', '')}".strip()
    if regel.terugzetting_van:
        return f"Teruggezet (regel {regel.terugzetting_van})"
    return TOOLNAMEN.get(regel.tool, regel.tool.replace("_", " ").capitalize())


def pagina(tenant: Tenant, nummer: int) -> tuple[Page[AgentLogboek], list[Rij]]:
    qs = (
        AgentLogboek.objects.filter(tenant=tenant)
        .exclude(tool__in=VERBORGEN_TOOLS)
        .order_by("-volgnummer")
    )
    pag = Paginator(qs, PER_PAGINA).get_page(nummer)
    regels = list(pag.object_list)
    teruggezet = set(
        AgentLogboek.objects.filter(
            tenant=tenant,
            terugzetting_van__in=[r.volgnummer for r in regels],
            uitkomst=AgentLogboek.Uitkomst.GELUKT,
        ).values_list("terugzetting_van", flat=True)
    )
    rijen = []
    for r in regels:
        badge, soort = BADGES.get(r.uitkomst, (r.uitkomst, "neutral"))
        handler = agent_actie.REGISTER.get(r.tool)
        is_teruggezet = r.volgnummer in teruggezet
        rijen.append(
            Rij(
                volgnummer=r.volgnummer,
                tijd=r.tijd,
                zin=_zin(r),
                badge="Teruggezet" if is_teruggezet else badge,
                badge_soort="neutral" if is_teruggezet else soort,
                sleutel=r.sleutel_label or ("Eigenaar" if r.maker_id else "MadeFlow"),
                domein=r.domein,
                wijzigingen=_wijzigingen(r.voor, r.na) if r.domein != "beveiliging" else [],
                kan_terugzetten=(
                    r.uitkomst == AgentLogboek.Uitkomst.GELUKT
                    and not r.terugzetting_van
                    and not is_teruggezet
                    and handler is not None
                    and handler.terug is not None
                ),
                teruggezet=is_teruggezet,
            )
        )
    return pag, rijen


def keten_status(tenant: Tenant) -> dict[str, Any]:
    """Ketenstatus voor de banner: gaaf tot het laatste anker, of beschadigd met pauze."""
    gepauzeerd = AgentToken.objects.filter(
        tenant=tenant, revoked_at__isnull=True, gepauzeerd_op__isnull=False
    ).exists()
    if gepauzeerd:
        alarm = (
            AgentLogboek.objects.filter(tenant=tenant, tool="alarm", na__soort="keten_breuk")
            .order_by("-volgnummer")
            .first()
        )
        return {
            "gaaf": False,
            "vanaf_regel": (alarm.na or {}).get("vanaf_regel") if alarm else None,
            "sinds": alarm.tijd if alarm else None,
        }
    anker = AgentLogboekAnker.objects.filter(tenant=tenant).order_by("-datum").first()
    return {"gaaf": True, "tot": anker.aangemaakt if anker else None}


def zet_terug(tenant: Tenant, volgnummer: int, door: AbstractBaseUser) -> Terugzet:
    """Herstel de toestand van vóór logregel ``volgnummer``, als niemand hem sindsdien wijzigde."""
    regel = AgentLogboek.objects.filter(tenant=tenant, volgnummer=volgnummer).first()
    if regel is None or regel.uitkomst != AgentLogboek.Uitkomst.GELUKT or regel.terugzetting_van:
        raise TerugzetFout("Deze regel kan niet worden teruggezet.")
    if AgentLogboek.objects.filter(
        tenant=tenant, terugzetting_van=volgnummer, uitkomst=AgentLogboek.Uitkomst.GELUKT
    ).exists():
        raise TerugzetFout("Deze wijziging is al teruggezet.")
    handler = agent_actie.REGISTER.get(regel.tool)
    if handler is None or handler.terug is None:
        raise TerugzetFout("Voor deze actie is geen terugzetten mogelijk.")
    try:
        params = handler.terug(_schoon(regel.voor), regel.object_id)
        voorbereid = handler.bereid(tenant, params)
    except agent_actie.ActieFout as exc:
        raise TerugzetFout(str(exc)) from exc
    nu_staat = _schoon(voorbereid.voor)
    toen_na = {k: v for k, v in _schoon(regel.na).items() if k in nu_staat}
    if nu_staat != toen_na:
        return Terugzet(
            gelukt=False,
            melding="Niet teruggezet: dit is na de AI-assistent nog door iemand aangepast.",
            verschil=_wijzigingen(toen_na, nu_staat),
        )
    with transaction.atomic():
        voorbereid.uitvoer()
        agent_logboek.schrijf(
            tenant,
            agent_logboek.Regel(
                tool=regel.tool,
                domein=regel.domein,
                uitkomst=AgentLogboek.Uitkomst.GELUKT,
                maker_id=door.pk,
                object_type=voorbereid.object_type,
                object_id=voorbereid.object_id,
                voor=voorbereid.voor,
                na={**voorbereid.na, "_zin": f"Teruggezet: {_zin(regel)}"},
                terugzetting_van=volgnummer,
            ),
        )
        log_activity(
            tenant=tenant,
            actor=door,
            action="agent_terugzetten",
            target_type=voorbereid.object_type,
            target_id=int(voorbereid.object_id) if voorbereid.object_id.isdigit() else None,
            target_label=_zin(regel)[:200],
        )
    return Terugzet(gelukt=True, melding=f"Teruggezet: {_zin(regel)}.")


def geef_vrij(tenant: Tenant, door: AbstractBaseUser) -> int:
    """Haal alle sleutels van de tenant van pauze; geeft het aantal.

    Een breuk in de keten die er nu is, legt de regel vast als ``erkende_breuk``; de nachtelijke
    controle alarmeert daar dan niet elke nacht opnieuw op (``agent_anker._na_erkenning``).
    """
    from api.services.agent_anker import eerste_breuk

    breuk = eerste_breuk(tenant)
    with transaction.atomic():
        aantal = AgentToken.objects.filter(tenant=tenant, gepauzeerd_op__isnull=False).update(
            gepauzeerd_op=None
        )
        agent_logboek.schrijf(
            tenant,
            agent_logboek.Regel(
                tool="vrijgeven",
                domein="beveiliging",
                uitkomst=AgentLogboek.Uitkomst.INFO,
                maker_id=door.pk,
                na={
                    "sleutels": aantal,
                    "op": timezone.now().isoformat(),
                    "erkende_breuk": breuk,
                },
            ),
        )
        log_activity(
            tenant=tenant,
            actor=door,
            action="agent_sleutels_vrijgegeven",
            target_type="tenant",
            target_id=tenant.pk,
            target_label=tenant.name,
        )
    return aantal

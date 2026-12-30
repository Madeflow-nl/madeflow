"""Nachtelijk anker en controle van het agent-logboek (ADR-0019 Regel 6, lagen 3 en 4).

``maak_anker`` legt per tenant per dag het laatste volgnummer en de hash vast (zelf ook een
logboekregel) en bewaart dat in ``AgentLogboekAnker``. Het controlegetal verlaat de server in de
nachtelijke platform-digest (``ankers_voor_digest``, 00:05); een ingevulde ontvanger krijgt
daarnaast altijd een losse mail.
``controleer`` rekent de keten na en vergelijkt hem met alle ankers; bij een breuk volgt een
alarm en gaan alle sleutels van die tenant op pauze tot een eigenaar vrijgeeft.

Het logboek is alleen-toevoegen, dus een breuk blijft voor altijd staan. Bij "Vrijgeven" legt
``geef_vrij`` de breuk vast die de eigenaar heeft gezien (``erkende_breuk``). Is de eerste breuk
daarna nog steeds die erkende, dan rekent de controle verder vanaf de vrijgeef-regel: een nieuwe
breuk ná het vrijgeven geeft opnieuw alarm, de oude niet elke nacht weer (koude blik 22 nov 2026).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from api.models import AgentLogboek, AgentLogboekAnker, AgentToken, anker_ontvanger
from api.services import agent_alarm, agent_logboek
from core.models import Tenant


@dataclass(frozen=True)
class Controle:
    tenant_id: int
    breuk_bij: int | None

    @property
    def gaaf(self) -> bool:
        return self.breuk_bij is None


@dataclass(frozen=True)
class DigestAnker:
    """Eén regel in de platform-digest: het anker van vandaag, of het ontbreken ervan."""

    tenant_naam: str
    volgnummer: int | None
    hash: str = ""

    @property
    def ontbreekt(self) -> bool:
        return self.volgnummer is None


def betrokken_tenants() -> list[Tenant]:
    """Tenants met de agent-ingang aan of met regels in het logboek."""
    # tenant-unscoped: nachtcron over alle tenants; geeft alleen tenant-id's, geen inhoud
    met_regels = AgentLogboek.objects.values_list("tenant_id", flat=True).distinct()
    return list(Tenant.objects.filter(Q(agent_api_actief=True) | Q(pk__in=met_regels)))


def maak_anker(tenant: Tenant, datum: date | None = None) -> AgentLogboekAnker:
    """Maak het anker van ``datum`` (standaard vandaag); idempotent per dag."""
    # audit: geen gebruikersactie - nachtelijke cron; het anker is zelf een logboekregel
    datum = datum or timezone.localdate()
    bestaand = AgentLogboekAnker.objects.filter(tenant=tenant, datum=datum).first()
    if bestaand is not None:
        return bestaand
    with transaction.atomic():
        regel = agent_logboek.schrijf(
            tenant,
            agent_logboek.Regel(
                tool="anker", domein="beveiliging", uitkomst=AgentLogboek.Uitkomst.INFO
            ),
        )
        anker = AgentLogboekAnker.objects.create(
            tenant=tenant, datum=datum, volgnummer=regel.volgnummer, hash=regel.hash
        )
    _mail_anker(tenant, anker)
    return anker


def ankers_voor_digest(datum: date | None = None) -> list[DigestAnker]:
    """De ankers van ``datum`` (standaard vandaag) voor de platform-digest, in 2 queries.

    Een betrokken tenant zonder anker staat erin als ontbrekend: dan draaide de ankerjob niet.
    """
    datum = datum or timezone.localdate()
    tenants = sorted(betrokken_tenants(), key=lambda t: t.name)
    ankers = {
        a.tenant_id: a
        # tenant-unscoped: platform-digest over alle betrokken tenants; alleen volgnummer en hash
        for a in AgentLogboekAnker.objects.filter(
            datum=datum, tenant_id__in=[t.pk for t in tenants]
        )
    }
    return [
        (
            DigestAnker(t.name, ankers[t.pk].volgnummer, ankers[t.pk].hash)
            if t.pk in ankers
            else DigestAnker(t.name, None)
        )
        for t in tenants
    ]


def _mail_anker(tenant: Tenant, anker: AgentLogboekAnker) -> None:
    # Bewust geen vergelijking met PLATFORM_DIGEST_EMAIL: een eigen installatie draait geen digest,
    # en ook op MadeFlow kan de digest een nacht falen. Een ingevulde ontvanger krijgt dus altijd
    # de losse mail; leeg = alleen de platform-digest (koude blik 22 nov 2026).
    ontvanger = anker_ontvanger(tenant.pk)
    if not ontvanger:
        return
    from branding.models import BrandKit
    from notifications.context import _build_brand_context
    from notifications.services import send_email

    onderwerp = f"Controlegetal logboek AI-assistenten {anker.datum:%d-%m-%Y} ({tenant.name})"
    context = _build_brand_context(tenant, BrandKit.load(tenant))
    context.update(
        {
            "subject": onderwerp,
            "preheader": f"Regel {anker.volgnummer}",
            "datum": anker.datum,
            "volgnummer": anker.volgnummer,
            "hash": anker.hash,
        }
    )
    send_email(
        template_name="emails/agent_logboek_anker.html",
        context=context,
        recipient_email=ontvanger,
        subject=onderwerp,
        tenant=tenant,
        email_type="agent_logboek_anker",
    )


def eerste_breuk(tenant: Tenant, vanaf: int = 1, vorige_hash: str = "") -> int | None:
    """Het eerste kapotte volgnummer vanaf ``vanaf`` (keten of anker), of ``None``."""
    breuk = agent_logboek.controleer_keten(tenant, vanaf, vorige_hash)
    ankers = AgentLogboekAnker.objects.filter(tenant=tenant, volgnummer__gte=vanaf).order_by(
        "volgnummer"
    )
    regels = dict(
        AgentLogboek.objects.filter(
            tenant=tenant, volgnummer__in=[a.volgnummer for a in ankers]
        ).values_list("volgnummer", "hash")
    )
    for anker in ankers:
        if regels.get(anker.volgnummer) != anker.hash:
            breuk = anker.volgnummer if breuk is None else min(breuk, anker.volgnummer)
            break
    return breuk


def pauzeer_sleutels(tenant: Tenant) -> int:
    """Zet alle actieve sleutels van ``tenant`` op pauze; geeft het aantal."""
    # audit: geen gebruikersactie - automatische pauze na een alarm; het alarm staat in het logboek
    return AgentToken.objects.filter(
        tenant=tenant, revoked_at__isnull=True, gepauzeerd_op__isnull=True
    ).update(gepauzeerd_op=timezone.now())


def _na_erkenning(tenant: Tenant, breuk: int) -> int | None:
    """Was ``breuk`` al erkend bij een vrijgeven, reken dan alleen verder vanaf die regel."""
    vrij = (
        AgentLogboek.objects.filter(tenant=tenant, tool="vrijgeven", volgnummer__gt=breuk)
        .order_by("-volgnummer")
        .first()
    )
    if vrij is None or not isinstance(vrij.na, dict) or vrij.na.get("erkende_breuk") != breuk:
        return breuk
    return eerste_breuk(tenant, vrij.volgnummer, vrij.vorige_hash)


def controleer(tenant: Tenant) -> Controle:
    """Controleer de keten en de ankers; bij een breuk alarm en pauze."""
    # audit: geen gebruikersactie - nachtelijke cron; uitkomst staat als regel in het logboek
    breuk = eerste_breuk(tenant)
    if breuk is not None:
        breuk = _na_erkenning(tenant, breuk)
    if breuk is None:
        agent_logboek.schrijf(
            tenant,
            agent_logboek.Regel(
                tool="controle", domein="beveiliging", uitkomst=AgentLogboek.Uitkomst.INFO
            ),
        )
        return Controle(tenant.pk, None)
    gepauzeerd = pauzeer_sleutels(tenant)
    agent_alarm.alarm(
        tenant, "keten_breuk", {"vanaf_regel": breuk, "sleutels_op_pauze": gepauzeerd}
    )
    return Controle(tenant.pk, breuk)

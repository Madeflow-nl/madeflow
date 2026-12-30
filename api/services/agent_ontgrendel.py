"""Dagelijkse TOTP-ontgrendeling van een sleutel met scope ``beheer`` (ADR-0019 Regel 3).

De code komt van het bevestigde TOTP-device van de maker van de sleutel; de AI-assistent kent dat
geheim niet. Een ontgrendeling geldt tot de eerstvolgende 04:00 (lokale tijd) en hooguit 20 uur.
De code zelf wordt nooit gelogd of teruggegeven. Elke poging is een regel in het logboek; een
ontgrendeling vanaf een nieuw adres geeft een alarm.

Koude blik 22 nov 2026: de code gaat langs hetzelfde TOTP-device als de login, en elke foute code
verhoogt de throttle van dat device. Na ``MAX_MISLUKT`` foute codes in 24 uur gaat de sleutel
daarom op pauze met een alarm, zodat iemand met alleen de sleutel de eigenaar niet uit zijn
login kan houden. En wie klanttekst las terwijl de sleutel op slot zat, begint de ontgrendeling
met de klanttekst-rem aan (Regel 5): het lezen wordt ``KLANTTEKST_VENSTER`` onthouden.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta

from django.core.cache import cache
from django.db import transaction
from django.utils import timezone

from accounts.services.totp import verify_login_code
from api.models import AgentLogboek, AgentOntgrendeling, AgentScope, AgentToken
from api.services import agent_alarm, agent_logboek
from api.services.agent_token import is_actieve_owner

MAX_DUUR = timedelta(hours=20)
EINDUUR = time(4, 0)
MAX_MISLUKT = 3
KLANTTEKST_VENSTER = timedelta(minutes=30)


class OntgrendelFout(Exception):
    """Ontgrendelen lukt niet; de melding is veilig om terug te geven."""


def tot_tijd(nu: datetime) -> datetime:
    """De eerstvolgende 04:00 lokale tijd na ``nu``, maar hooguit 20 uur verder."""
    lokaal = timezone.localtime(nu)
    einde = lokaal.replace(hour=EINDUUR.hour, minute=0, second=0, microsecond=0)
    if einde <= lokaal:
        einde = timezone.make_aware(
            datetime.combine(lokaal.date() + timedelta(days=1), EINDUUR),
            timezone.get_current_timezone(),
        )
    return min(einde, lokaal + MAX_DUUR)


def actieve(token_id: int, nu: datetime | None = None) -> AgentOntgrendeling | None:
    """De lopende ontgrendeling van een sleutel, of ``None``."""
    nu = nu or timezone.now()
    return (
        # tenant-unscoped: token_id komt van de geauthenticeerde sleutel, die aan één tenant hangt
        AgentOntgrendeling.objects.filter(token_id=token_id, van__lte=nu, tot__gt=nu)
        .order_by("-van")
        .first()
    )


def _log(token: AgentToken, uitkomst: str, **na: object) -> None:
    agent_logboek.schrijf(
        token.tenant,
        agent_logboek.Regel(
            tool="ontgrendel",
            domein="beveiliging",
            uitkomst=uitkomst,
            sleutel_id=token.pk,
            sleutel_label=token.label,
            maker_id=token.uitgegeven_door_id,
            na=dict(na) or None,
        ),
    )


def _klanttekst_sleutel(token_id: int) -> str:
    return f"agent:klanttekst:{token_id}"


def onthoud_klanttekst(token_id: int) -> None:
    """Onthoud dat deze sleutel klanttekst las, ook als hij nu op slot zit."""
    cache.set(
        _klanttekst_sleutel(token_id),
        timezone.now().isoformat(),
        int(KLANTTEKST_VENSTER.total_seconds()),
    )


def _klanttekst_gelezen_op(token_id: int) -> datetime | None:
    waarde = cache.get(_klanttekst_sleutel(token_id))
    return datetime.fromisoformat(waarde) if isinstance(waarde, str) else None


def _mislukt_recent(token: AgentToken) -> int:
    return AgentLogboek.objects.filter(
        tenant=token.tenant,
        sleutel_id=token.pk,
        tool="ontgrendel",
        uitkomst=AgentLogboek.Uitkomst.GEWEIGERD,
        na__reden="code",
        tijd__gte=timezone.now() - timedelta(hours=24),
    ).count()


def _blokkeer(token: AgentToken) -> None:
    AgentToken.objects.filter(tenant=token.tenant, pk=token.pk, gepauzeerd_op__isnull=True).update(
        gepauzeerd_op=timezone.now()
    )
    agent_alarm.alarm(
        token.tenant,
        "ontgrendel_mislukt",
        {"foute_codes": MAX_MISLUKT},
        sleutel_id=token.pk,
        sleutel_label=token.label,
    )


def ontgrendel(token: AgentToken, code: str, ip: str | None) -> AgentOntgrendeling:
    """Ontgrendel ``token`` met een TOTP-code van zijn maker. Faalt met ``OntgrendelFout``."""
    # audit: geen gebruikersactie - elke poging staat als regel in het agent-logboek
    if not token.heeft_scope(AgentScope.BEHEER):
        _log(token, AgentLogboek.Uitkomst.GEWEIGERD, reden="geen_beheer")
        raise OntgrendelFout("Deze sleutel heeft geen beheerrechten; ontgrendelen is niet nodig.")
    maker = token.uitgegeven_door
    if maker is None or not is_actieve_owner(maker, token.tenant):
        _log(token, AgentLogboek.Uitkomst.GEWEIGERD, reden="maker")
        raise OntgrendelFout("De code klopt niet.")
    if _mislukt_recent(token) >= MAX_MISLUKT:
        # Niet meer langs het device: dat zou de login-throttle van de eigenaar verder opdrijven.
        _blokkeer(token)
        raise OntgrendelFout("Te veel foute codes; de sleutel staat op pauze.")
    with transaction.atomic():
        device = verify_login_code(maker, code)
    if device is None:
        _log(token, AgentLogboek.Uitkomst.GEWEIGERD, reden="code")
        if _mislukt_recent(token) >= MAX_MISLUKT:
            _blokkeer(token)
            raise OntgrendelFout("Te veel foute codes; de sleutel staat op pauze.")
        raise OntgrendelFout("De code klopt niet.")

    nu = timezone.now()
    adres = agent_logboek.ip_hash(ip)
    bekend = bool(adres) and token.ontgrendelingen.filter(ip_hash=adres).exists()
    ontgrendeling = AgentOntgrendeling.objects.create(
        tenant=token.tenant,
        token=token,
        van=nu,
        tot=tot_tijd(nu),
        ip_hash=adres,
        klanttekst_gelezen_op=_klanttekst_gelezen_op(token.pk),
    )
    agent_logboek.schrijf(
        token.tenant,
        agent_logboek.Regel(
            tool="ontgrendel",
            domein="beveiliging",
            uitkomst=AgentLogboek.Uitkomst.GELUKT,
            sleutel_id=token.pk,
            sleutel_label=token.label,
            maker_id=token.uitgegeven_door_id,
            ontgrendel_id=ontgrendeling.pk,
            ip=ip,
            na={"tot": timezone.localtime(ontgrendeling.tot).isoformat(), "bekend_adres": bekend},
        ),
    )
    if not bekend:
        agent_alarm.alarm(
            token.tenant,
            "nieuw_ip",
            {"ontgrendeld_tot": f"{timezone.localtime(ontgrendeling.tot):%d-%m %H:%M}"},
            sleutel_id=token.pk,
            sleutel_label=token.label,
        )
    return ontgrendeling

"""Schrijftools van de inkoopsleutel: bon, herlezen, annuleren, koppelen, handmatig, bevestigen.

Direct, zonder voorstel; elke actie (ook een weigering) een logboekregel via ``log_inkoop``,
met alleen levering-id's en statussen, nooit bestandsinhoud of bestandsnaam. Het werk zelf zit
in ``sourcing/services`` (ADR-0002): één pad voor scherm en agent (ADR-0019 Regel 8).

Bevestigen gaat langs ``bevestig_levering`` (grenzen 1-3, nooit ``toch``) plus grens 4, alleen
voor de agent: per gekoppelde productregel stuurt de agent het netto dat hij zelf verwacht, en
wijkt dat meer dan 1% af van wat de server telt, dan bevestigt er niets. Het biolabel van een
regel verandert de agent nooit, en een handmatige levering kan alleen bij een bestaande
leverancier (besluit productowner 22 nov 2026, 1a en 2a).
"""

from __future__ import annotations

import datetime
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from django.db import transaction

from api.models import AgentLogboek, AgentToken
from api.services.agent_inkoop_log import log_inkoop
from core.services.activity_log import log_activity
from recipes.models import Ingredient
from sourcing.models import Levering, Leveringsregel, LeveringStatus, RegelSoort, Supplier
from sourcing.services.bon_aanbieden import bied_bon_aan, kick_parse_pakbon
from sourcing.services.levering_acties import annuleer_levering, start_herlees_levering

# Bewust de interne helpers van de bevestig-service: grens 4 vergelijkt met precies het gewicht
# dat grens 2 en de massabalans tellen, en de weigering noemt grens 1-3 en 4 in één keer.
from sourcing.services.levering_bevestigen import (
    BevestigFout,
    _grens_redenen,
    _regel_grammen,
    bevestig_levering,
)
from sourcing.services.levering_handmatig import (
    HandmatigeLeveringError,
    HandmatigeRegel,
    maak_handmatige_levering,
)
from sourcing.services.leveringsregel_edit import regel_klopt, set_regel_inhoud

Uitkomst = AgentLogboek.Uitkomst
NETTO_MARGE = Decimal("0.01")


class InkoopFout(Exception):
    """De actie mag niet; ``status`` is de HTTP-status voor de agent."""

    def __init__(self, melding: str, status: int = 409, redenen: list[str] | None = None) -> None:
        super().__init__(melding)
        self.status = status
        self.redenen = redenen or []


def _levering(token: AgentToken, levering_id: int) -> Levering:
    levering: Levering | None = (
        Levering.objects.for_tenant(token.tenant).filter(pk=levering_id).first()
    )
    if levering is None:
        raise InkoopFout("Levering niet gevonden.", status=404)
    return levering


def _audit(token: AgentToken, actie: str, levering: Levering) -> None:
    log_activity(
        tenant=token.tenant,
        actor=token.uitgegeven_door,
        action=actie,
        target_type="levering",
        target_id=levering.pk,
        target_label=f"Levering {levering.pk}",
        changes={"via": {"old": "", "new": f"agent {token.label}"}},
    )


def bon_aanbieden(token: AgentToken, bestand: Any, ip: str | None = None) -> Levering:
    """Maak een concept-levering van een al door de serializer gecontroleerde PDF."""
    levering = bied_bon_aan(token.tenant, bestand, actor=token.uitgegeven_door, via="agent")
    log_inkoop(
        token,
        "bon_aanbieden",
        levering.pk,
        None,
        {"status": levering.status},
        Uitkomst.GELUKT,
        ip=ip,
    )
    return levering


def _actie(
    token: AgentToken,
    tool: str,
    levering_id: int,
    ip: str | None,
    uitvoeren: Callable[[Levering], None],
    actie: str,
) -> Levering:
    levering = _levering(token, levering_id)
    voor = {"status": levering.status}
    try:
        uitvoeren(levering)
    except (ValueError, InkoopFout) as exc:
        log_inkoop(token, tool, levering.pk, voor, None, Uitkomst.GEWEIGERD, ip=ip)
        raise InkoopFout(str(exc)) from exc
    log_inkoop(token, tool, levering.pk, voor, {"status": levering.status}, Uitkomst.GELUKT, ip=ip)
    _audit(token, actie, levering)
    return levering


def _herlees(levering: Levering) -> None:
    start_herlees_levering(levering)
    kick_parse_pakbon(levering.pk)


def _annuleer(levering: Levering) -> None:
    if levering.status != LeveringStatus.CONCEPT:
        raise InkoopFout("Alleen een concept-levering kan via de agent geannuleerd worden.")
    annuleer_levering(levering)


def levering_herlezen(token: AgentToken, levering_id: int, ip: str | None = None) -> Levering:
    """Laat de bon van een niet-bevestigde levering opnieuw lezen."""
    return _actie(token, "levering_herlezen", levering_id, ip, _herlees, "levering_opnieuw_gelezen")


def levering_annuleren(token: AgentToken, levering_id: int, ip: str | None = None) -> Levering:
    """Annuleer een concept-levering (verkeerde of dubbele bon)."""
    return _actie(token, "levering_annuleren", levering_id, ip, _annuleer, "levering_geannuleerd")


def _regel_stand(regel: Leveringsregel) -> dict[str, Any]:
    return {
        "regel_id": regel.pk,
        "ingredient_id": regel.ingredient_id,
        "netto_gewicht_g": str(regel.netto_gewicht_g) if regel.netto_gewicht_g else None,
    }


def regel_koppelen(
    token: AgentToken,
    levering_id: int,
    regel_id: int,
    *,
    ingredient_id: int,
    inhoud_per_stuk: Decimal | None,
    inhoud_eenheid: str,
    stuks_per_colli: Decimal | None,
    ip: str | None = None,
) -> Leveringsregel:
    """Koppel een regel van een concept aan een ingrediënt; de server rekent het netto zelf.

    Inhoud en stuks per colli via ``set_regel_inhoud`` (de prijs blijft staan), daarna
    ``regel_klopt`` met het biolabel zoals de bon is gelezen.
    """
    levering = _levering(token, levering_id)
    regel: Leveringsregel | None = levering.regels.filter(pk=regel_id).first()
    if regel is None:
        raise InkoopFout("Regel niet gevonden.", status=404)
    voor = _regel_stand(regel)
    try:
        if levering.status != LeveringStatus.CONCEPT:
            raise InkoopFout("Alleen een regel van een concept-levering kan gekoppeld worden.")
        ingredient = Ingredient.objects.filter(
            tenant=token.tenant, pk=ingredient_id, is_active=True
        ).first()
        if ingredient is None:
            raise InkoopFout("Onbekend ingrediënt.", status=400)
        with transaction.atomic():
            set_regel_inhoud(
                regel,
                inhoud_per_stuk=inhoud_per_stuk,
                inhoud_eenheid=inhoud_eenheid,
                inkoopprijs=regel.inkoopprijs,
                prijs_soort=regel.prijs_soort,
                stuks_per_colli=stuks_per_colli,
                prijs_incl_btw=regel.prijs_incl_btw,
                hercontroleren=False,
            )
            regel_klopt(
                regel,
                ingredient=ingredient,
                is_organic=regel.is_organic,
                inhoud_per_stuk=None,
                inhoud_eenheid="",
            )
    except (ValueError, InkoopFout) as exc:
        log_inkoop(token, "regel_koppelen", levering.pk, voor, None, Uitkomst.GEWEIGERD, ip=ip)
        raise InkoopFout(str(exc), status=getattr(exc, "status", 400)) from exc
    log_inkoop(
        token, "regel_koppelen", levering.pk, voor, _regel_stand(regel), Uitkomst.GELUKT, ip=ip
    )
    _audit(token, "pakbonregel_bevestigd", levering)
    return regel


def levering_handmatig(
    token: AgentToken,
    *,
    leverancier: str,
    leveringsdatum: datetime.date,
    regels: list[HandmatigeRegel],
    ip: str | None = None,
) -> Levering:
    """Voer een levering zonder bon in als concept, bij een bestaande leverancier (op naam)."""
    supplier: Supplier | None = (
        Supplier.objects.filter(tenant=token.tenant, name__iexact=leverancier.strip())
        .order_by("-is_active", "created_at")
        .first()
    )
    try:
        if supplier is None:
            raise InkoopFout("Onbekende leverancier; de agent maakt geen nieuwe aan.", status=400)
        levering = maak_handmatige_levering(
            tenant=token.tenant,
            supplier=supplier,
            leveringsdatum=leveringsdatum,
            regels=regels,
            als_concept=True,
        )
    except (HandmatigeLeveringError, InkoopFout) as exc:
        log_inkoop(token, "levering_handmatig", None, None, None, Uitkomst.GEWEIGERD, ip=ip)
        raise InkoopFout(str(exc), status=400) from exc
    na = {"status": levering.status, "regels": len(regels)}
    log_inkoop(token, "levering_handmatig", levering.pk, None, na, Uitkomst.GELUKT, ip=ip)
    _audit(token, "levering_handmatig_ingevoerd", levering)
    return levering


def _kg(gram: Decimal) -> str:
    return f"{(gram / 1000).quantize(Decimal('0.01'))}"


def _grens4_redenen(regels: list[Leveringsregel], verwacht: dict[int, Decimal]) -> list[str]:
    """Grens 4: het verwachte netto per gekoppelde productregel, hooguit 1% naast de server."""
    redenen: list[str] = []
    eigen = {regel.pk for regel in regels}
    for regel_id in sorted(set(verwacht) - eigen):
        redenen.append(f"Regel {regel_id} hoort niet bij deze levering.")
    for regel in regels:
        if regel.regel_soort != RegelSoort.PRODUCT or not regel.ingredient_id:
            continue
        opgegeven = verwacht.get(regel.pk)
        if opgegeven is None:
            redenen.append(f"{regel.ruwe_naam}: geef het verwachte netto mee.")
            continue
        server = _regel_grammen(regel)
        if server is not None and abs(opgegeven - server) > server * NETTO_MARGE:
            redenen.append(
                f"{regel.ruwe_naam}: verwacht {_kg(opgegeven)} kg, de server telt "
                f"{_kg(server)} kg; dat is meer dan 1% verschil."
            )
    return redenen


def levering_bevestigen(
    token: AgentToken, levering_id: int, verwacht: dict[int, Decimal], ip: str | None = None
) -> Levering:
    """Bevestig een concept langs grens 1-4; ``verwacht`` is regel-id -> netto in gram."""
    levering = _levering(token, levering_id)
    voor = {"status": levering.status}
    try:
        if levering.status != LeveringStatus.CONCEPT:
            raise InkoopFout("Alleen een concept-levering kan via de agent bevestigd worden.")
        regels = list(levering.regels.all())
        grens4 = _grens4_redenen(regels, verwacht)
        if grens4:
            raise BevestigFout(_grens_redenen(levering, regels) + grens4)
        bevestig_levering(levering, actor=token.uitgegeven_door)
    except (InkoopFout, BevestigFout) as exc:
        log_inkoop(token, "levering_bevestigen", levering.pk, voor, None, Uitkomst.GEWEIGERD, ip=ip)
        redenen = exc.redenen if isinstance(exc, BevestigFout) else []
        if isinstance(exc, BevestigFout) and exc.vragen:
            # De inkoopsleutel ziet geen prijzen (docs/features/agent-ingang.md): wel welke regel.
            redenen = [
                f"Regel {vraag.regel_id}: prijs of gewicht is onlogisch; de bakker beantwoordt de "
                "vraag in het scherm Leveringen controleren."
                for vraag in exc.vragen
            ]
        raise InkoopFout("Deze levering is niet bevestigd.", redenen=redenen or [str(exc)]) from exc
    na = {"status": levering.status}
    log_inkoop(token, "levering_bevestigen", levering.pk, voor, na, Uitkomst.GELUKT, ip=ip)
    return levering

"""Een levering bevestigen, met grenzen die een foute bevestiging tegenhouden (ADR-0019 Regel 8).

Het enige pad naar ``BEVESTIGD``: het reviewscherm en (later) de agent-ingang gebruiken het allebei
(V-I1). Grenzen uit ``PLAN_AGENT_INKOOP.md``: 1) de bon rekent niet rond, tenzij hij geen prijzen
heeft; 2) een productregel weegt meer dan ``MAX_REGEL_KG``; 3) een gekoppelde productregel heeft
geen bekend gewicht. "Gewicht" is wat de massabalans telt (``massabalans._regel_grammen``): het
bevestigde netto, anders de bonhoeveelheid in kg/g; grens 3 houdt dus "3 dozen" tegen, niet
"250 kg" op de bon (besluit 22 nov 2026, 1a). De bakker kan met een reden toch bevestigen
(besluit 3a); de agent geeft nooit ``toch`` mee.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import TYPE_CHECKING

from django.db import transaction
from django.http import HttpRequest

from core.services.activity_log import log_activity
from recipes.services.recipe_import.units import to_grams
from sourcing.models import (
    BonControleStatus,
    Levering,
    Leveringsregel,
    LeveringStatus,
    RegelSoort,
)
from sourcing.services.kostprijs import werk_kostprijzen_bij
from sourcing.services.match import learn_prijzen
from sourcing.services.vragen import (
    Vraag,
    gewichtsvragen,
    onbeantwoord,
    prijsvragen,
    verwerk_btw,
)

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser

# Bovengrens per regel. Nog geen tenantinstelling (er is geen sourcingprofiel per tenant);
# 400 kg is ruim boven de grootste normale regel (10 zakken van 25 kg = 250 kg).
MAX_REGEL_KG = Decimal("400")
MIN_REDEN_LENGTE = 10

_BON_GOED = {BonControleStatus.ROND, BonControleStatus.GEEN_PRIJZEN}


class BevestigFout(Exception):
    """De levering mag (nu) niet bevestigd worden; ``redenen`` zijn zinnen voor de bakker.

    ``toch_mogelijk`` is ``True`` als alleen grenzen in de weg zitten: dan kan de bakker met
    een reden toch bevestigen. Bij een verkeerde status (geannuleerd, mislukt) kan dat niet.
    """

    def __init__(
        self,
        redenen: list[str],
        *,
        toch_mogelijk: bool = True,
        vragen: list[Vraag] | None = None,
    ) -> None:
        super().__init__("; ".join(redenen))
        self.redenen = redenen
        self.toch_mogelijk = toch_mogelijk
        self.vragen = vragen or []


def _regel_grammen(regel: Leveringsregel) -> Decimal | None:
    """Het gewicht waarmee de massabalans deze regel telt, of ``None`` als onbekend."""
    netto = regel.netto_gewicht_g
    if netto is not None and netto > 0:
        return netto
    # Nooit to_grams(""): dat valt terug op grammen, en "4" zonder eenheid is geen 4 gram.
    return to_grams(regel.hoeveelheid, regel.eenheid).grams if regel.eenheid.strip() else None


def _grens_redenen(levering: Levering, regels: list[Leveringsregel]) -> list[str]:
    """Welke grenzen deze levering raakt; leeg = mag bevestigd worden."""
    redenen: list[str] = []
    if levering.controle_status not in _BON_GOED:
        redenen.append("De bon rekent niet rond; controleer de prijzen en het totaal.")
    max_g = MAX_REGEL_KG * 1000
    for regel in regels:
        if regel.regel_soort != RegelSoort.PRODUCT:
            continue
        gram = _regel_grammen(regel)
        if gram is not None and gram > max_g:
            kg = (gram / 1000).quantize(Decimal("1"))
            redenen.append(f"{regel.ruwe_naam}: {kg} kg is meer dan {MAX_REGEL_KG} kg per regel.")
        if regel.ingredient_id and gram is None:
            redenen.append(f"{regel.ruwe_naam}: het gewicht is onbekend; vul de inhoud in.")
    return redenen


def vragen_bij_levering(levering: Levering, regels: list[Leveringsregel]) -> list[Vraag]:
    """Wat de bakker nog moet beantwoorden voordat deze levering bevestigd kan worden.

    Is er een grens geraakt, dan schrijft de bevestiging geen kostprijs en is er dus ook geen
    prijsvraag; het gewicht telt wel in de massabalans en blijft een vraag.
    """
    for regel in regels:
        regel.levering = levering
    vragen = gewichtsvragen(regels, max_gram=MAX_REGEL_KG * 1000)
    if not _grens_redenen(levering, regels):
        vragen += prijsvragen(regels, ook_concept=True)
    return vragen


def bevestig_levering(
    levering: Levering,
    *,
    actor: AbstractBaseUser | AnonymousUser | None,
    toch: bool = False,
    reden: str = "",
    antwoorden: Mapping[str, str] | None = None,
    request: HttpRequest | None = None,
) -> Levering:
    """Zet een concept-levering op bevestigd, leer de prijzen en log de actie.

    Waarheids-contract:
    - al bevestigd -> niets doen (geen tweede ``learn_prijzen``, geen tweede logregel);
    - geannuleerd of mislukt -> ``BevestigFout`` met ``toch_mogelijk=False``;
    - een grens geraakt en niet ``toch`` -> ``BevestigFout`` met de redenen;
    - een onlogische prijs of gewicht zonder antwoord in ``antwoorden`` -> ``BevestigFout``, ook
      voor de agent: die geeft nooit antwoorden mee, dus dan wacht de levering op de bakker;
    - zonder geraakte grens lopen de prijzen door naar ``Ingredient.cost_per_kg``;
    - ``toch`` zonder reden van minstens ``MIN_REDEN_LENGTE`` tekens -> ``BevestigFout``.

    De statuswissel is een voorwaardelijke ``UPDATE`` (alleen vanaf concept): twee gelijktijdige
    klikken bevestigen hem één keer, zonder lock.
    """
    if levering.status == LeveringStatus.BEVESTIGD:
        return levering
    if levering.status != LeveringStatus.CONCEPT:
        raise BevestigFout(
            ["Alleen een concept-levering kan bevestigd worden."], toch_mogelijk=False
        )

    regels = list(levering.regels.select_related("ingredient"))
    redenen = _grens_redenen(levering, regels)
    reden = reden.strip()
    if redenen and not toch:
        raise BevestigFout(redenen)
    if redenen and len(reden) < MIN_REDEN_LENGTE:
        raise BevestigFout(
            [f"Geef een reden van minstens {MIN_REDEN_LENGTE} tekens om toch te bevestigen."]
        )

    antwoorden = antwoorden or {}
    vragen = vragen_bij_levering(levering, regels)
    open_vragen = onbeantwoord(vragen, antwoorden)
    if open_vragen:
        raise BevestigFout(
            [f"{vraag.titel}." for vraag in open_vragen], toch_mogelijk=False, vragen=vragen
        )

    # Alles of niets: bevestigd zonder kostprijs of logregel is met opnieuw klikken niet te herstellen.
    with transaction.atomic():
        gewijzigd = Levering.objects.filter(
            tenant_id=levering.tenant_id, pk=levering.pk, status=LeveringStatus.CONCEPT
        ).update(status=LeveringStatus.BEVESTIGD)
        levering.status = LeveringStatus.BEVESTIGD
        if not gewijzigd:
            return levering

        overslaan = verwerk_btw(regels, antwoorden)
        # De bakker heeft de prijzen gezien: pas nu zijn ze het ijkpunt voor de volgende bon.
        learn_prijzen(levering)
        # Toch bevestigd ondanks een grens: prijs of gewicht staat niet vast, dus geen kostprijs.
        if not redenen:
            werk_kostprijzen_bij(regels, actor=actor, overslaan=overslaan)
        changes = {}
        if redenen:
            changes["toch_bevestigd"] = {"old": "", "new": reden}
            changes["grenzen"] = {"old": "", "new": " ".join(redenen)}
        teksten = [f"{v.titel}: {antwoorden[v.sleutel]}." for v in vragen]
        gevraagd = {v.ingredient_id for v in vragen}
        teksten += [
            f"{regel.ruwe_naam}: oude prijs gehouden."
            for regel in regels
            if (regel.levering_id, regel.ingredient_id) in overslaan
            and regel.ingredient_id not in gevraagd
        ]
        if teksten:
            changes["antwoorden"] = {"old": "", "new": " ".join(teksten)}
        log_activity(
            tenant=levering.tenant,
            actor=actor,
            action="levering_bevestigd",
            target_type="levering",
            target_id=levering.pk,
            target_label=f"Levering {levering.pk}",
            changes=changes or None,
            request=request,
        )
    return levering

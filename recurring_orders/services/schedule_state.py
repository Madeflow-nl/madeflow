"""In welke toestand een vaste bestelling zit: loopt (eventueel gepauzeerd), wacht of gestopt.

Eén bron voor alle schermen. Zonder deze functie leidt elk scherm de toestand
zelf af uit ``is_active``, en dat liep al uit elkaar: het klantdetail toonde
"Actief" ongeacht de werkelijkheid, terwijl het herhalingen-overzicht "Gestopt"
zei en de bestellijst "gestopt" achter de frequentie plakte.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING

from django.utils import timezone, translation
from django.utils.formats import date_format
from django.utils.translation import get_language
from django.utils.translation import gettext as _

if TYPE_CHECKING:
    from recurring_orders.models import OrderSchedule

#: Er wordt gebakken.
STATE_RUNNING = "running"
#: Loopt, maar de klant of bakker pauzeerde tot en met `paused_until`. Telt als
#: lopend (de cron pakt hem na de pauze vanzelf op); alleen de woorden en de knop
#: Hervat verschillen (PLAN_HERHAALBESTELLING_BEGRIJPELIJK COMMIT_04).
STATE_PAUSED = "paused"
#: Aangevraagd, wacht op de eerste iDEAL-betaling. Er wordt niets gebakken en
#: niets afgeschreven.
STATE_AWAITING = "awaiting"
#: Bewust beeindigd, door de klant of door de bakker.
STATE_STOPPED = "stopped"


@dataclass(frozen=True)
class ScheduleState:
    """De toestand plus de woorden die erbij horen.

    Twee labels omdat er twee lezers zijn. De klant leest "Wacht op jou": hij
    moet iets doen. De bakker leest "Wacht op bevestiging": hij moet juist
    wachten. Zelfde toestand, ander publiek, dus twee teksten en een bron.

    Het klant-label van een lopende herhaling is leeg: rust is de norm, en een
    chip die bij iedereen altijd staat vertelt niets.
    """

    state: str
    klant_label: str
    bakker_label: str
    gepauzeerd_tot: date | None = None

    @property
    def loopt(self) -> bool:
        return self.state in (STATE_RUNNING, STATE_PAUSED)

    @property
    def gepauzeerd(self) -> bool:
        return self.state == STATE_PAUSED

    @property
    def wacht(self) -> bool:
        return self.state == STATE_AWAITING

    @property
    def gestopt(self) -> bool:
        return self.state == STATE_STOPPED


_RUNNING = ScheduleState(state=STATE_RUNNING, klant_label="", bakker_label="Actief")
_AWAITING = ScheduleState(
    state=STATE_AWAITING,
    klant_label="Wacht op jou",
    bakker_label="Wacht op bevestiging",
)
_STOPPED = ScheduleState(state=STATE_STOPPED, klant_label="Gestopt", bakker_label="Gestopt")


#: De datum in "Gepauzeerd tot ..." per taal; Nederlands blijft de bron ("j b", zie `schedule_state`).
_PAUZE_FORMAAT = {"en": "j F", "de": "j. F", "fr": "j F"}


def bakker_status_label(toestand: ScheduleState) -> str:
    """Het statuswoord voor de bakker in de taal van het scherm.

    ``ScheduleState.bakker_label`` blijft de Nederlandse bron (ook voor de klantkant en
    de tests); alleen de weergave in de backoffice gaat hierlangs.
    """
    taal = (get_language() or "nl")[:2]
    if toestand.gepauzeerd and toestand.gepauzeerd_tot is not None:
        if taal in _PAUZE_FORMAAT:
            datum = date_format(toestand.gepauzeerd_tot, _PAUZE_FORMAAT[taal])
            return _("Gepauzeerd tot %(datum)s") % {"datum": datum}
        return toestand.bakker_label
    if toestand.wacht:
        return _("Wacht op bevestiging")
    if toestand.gestopt:
        return _("Gestopt")
    return _("Actief")


def schedule_state(schedule: OrderSchedule) -> ScheduleState:
    """Zeg in welke toestand deze vaste bestelling zit: loopt, gepauzeerd, wacht of gestopt.

    Waarheids-contract: leest alleen ``is_active``, ``awaiting_confirmation`` en
    ``paused_until`` van de meegegeven rij (plus de datum van vandaag voor de
    pauze), doet geen query en muteert niets. Een pauze die voorbij is telt niet.

    De combinatie "loopt en wacht tegelijk" is door een CheckConstraint verboden
    en hoort niet te bestaan. Komt hij er toch (een oude rij, een admin-vinkje,
    een migratie van buitenaf), dan telt ``is_active``: de cron kijkt daarnaar,
    dus dat is wat er echt gebeurt. Liever een scherm dat de waarheid vertelt
    dan een functie die struikelt.
    """
    if schedule.is_active:
        tot = schedule.paused_until
        if tot is not None and tot >= timezone.localdate():
            with translation.override("nl"):
                label = f"Gepauzeerd tot {date_format(tot, 'j b')}"
            return ScheduleState(
                state=STATE_PAUSED, klant_label=label, bakker_label=label, gepauzeerd_tot=tot
            )
        return _RUNNING
    if schedule.awaiting_confirmation:
        return _AWAITING
    return _STOPPED


def schedule_run_label(schedule: OrderSchedule, freq_label: str) -> str:
    """Het label bij een bestelling: het ritme plus wat er nu geldt.

    Waarheids-contract: puur. Een herhaling die niet loopt belooft nooit een
    "volgende <datum>", want de cron genereert niets meer. Wachtend en gestopt
    zijn daarbij niet hetzelfde: bij de eerste komt er nog brood zodra de klant
    bevestigt, bij de tweede niet meer.

    Eén functie voor de quickview en de lijst-API. Ze rekenden dit allebei zelf
    uit, met dezelfde tekst en dus ook dezelfde fout: allebei zeiden ze
    "gestopt" bij een aanvraag die nog wachtte.
    """
    from django.utils.formats import date_format

    toestand = schedule_state(schedule)
    if toestand.wacht:
        return _("%(ritme)s - wacht op bevestiging") % {"ritme": freq_label}
    if toestand.gestopt:
        return _("%(ritme)s - gestopt") % {"ritme": freq_label}
    if schedule.next_run_date is not None:
        # Nooit een overgeslagen dag als "volgende" (COMMIT_18).
        return _("%(ritme)s - volgende %(datum)s") % {
            "ritme": freq_label,
            "datum": date_format(schedule.volgende_levering, "d-m-Y"),
        }
    return str(freq_label)


@dataclass(frozen=True)
class ScheduleAction:
    """Eén knop of menuregel op een vaste bestelling in de backoffice.

    ``key`` is wat de UI aan de handler koppelt (het overzicht en het paneel
    delen dezelfde template), ``label`` is wat de bakker leest, ``danger``
    zegt of de knop rood hoort te zijn.
    """

    key: str
    label: str
    danger: bool = False


ACTION_EDIT = "edit"
ACTION_PAYMENT = "payment"
ACTION_RESEND_INVITE = "resend_invite"
ACTION_PAUSE = "pause"
ACTION_STOP = "stop"


def schedule_actions(
    schedule: OrderSchedule, *, mandate_pending: bool
) -> tuple[ScheduleAction, ...]:
    """Welke acties de bakker op deze vaste bestelling kan doen, in volgorde.

    Waarheids-contract: puur. Leidt alles af uit ``schedule_state`` en de
    meegegeven machtigingsstand, doet geen query en muteert niets.

    Eén bron voor het kebab-menu op de rij en de knoppenbalk in het paneel.
    Beoordeelden die de toestand elk zelf, dan zou de ene wel en de andere
    geen "Pauzeren" tonen bij precies dezelfde afspraak.

    Lopend: wijzigen, betaalwijze, pauzeren, stoppen. Wachtend: betaalwijze en de
    aanvraag intrekken; pauzeren slaat nergens op zolang er niets loopt.
    Gestopt: niets, dat is verleden tijd. "Mail opnieuw sturen" hangt niet aan
    de toestand maar aan een openstaande machtiging, en staat daarom apart.
    """
    toestand = schedule_state(schedule)
    if toestand.gestopt:
        return ()
    acties: list[ScheduleAction] = []
    if toestand.loopt:
        # Alleen als de afspraak loopt: een wachtende aanvraag heeft de klant nog
        # niet bevestigd (PLAN_HERHALING_WIJZIGEN_BAKKER, UI-anker States).
        acties.append(ScheduleAction(ACTION_EDIT, _("Wijzigen")))
    acties.append(ScheduleAction(ACTION_PAYMENT, _("Betaalwijze wijzigen")))
    if mandate_pending:
        acties.append(ScheduleAction(ACTION_RESEND_INVITE, _("Mail opnieuw sturen")))
    if toestand.loopt:
        acties.append(ScheduleAction(ACTION_PAUSE, _("Pauzeren")))
        acties.append(ScheduleAction(ACTION_STOP, _("Stoppen"), danger=True))
    else:
        acties.append(ScheduleAction(ACTION_STOP, _("Aanvraag intrekken"), danger=True))
    return tuple(acties)

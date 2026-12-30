"""Een vaste bestelling in één keer wijzigen: afhaalpunt, ritme, volgende keer en regels.

De klant-UI stuurde vier losse calls na elkaar; bij de eerste fout bleef staan wat al
gelukt was. Deze service draait dezelfde stappen in één transactie (alles of niets) en
geeft terug wat er veranderde, zodat er één mail over de hele wijziging kan gaan
(PLAN_HERHALING_WIJZIGEN_BAKKER). De klaarstaande bestelling houdt zijn eigen
savepoint: kan die de wijziging niet dragen, dan blijft hij staan en wijzigt de vaste
bestelling wel (`levering_wijzig.pas_regels_toe_op_klaarstaande`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.utils.translation import gettext, gettext_noop

from core.models.audit_log import ActorType
from recurring_orders.models import OrderSchedule
from recurring_orders.services.levering_wijzig import (
    KlaarstaandResultaat,
    controleer_verwachte_bestelling,
)
from recurring_orders.services.template_edit import (
    InactiveScheduleError,
    InvalidProductForTemplateError,
    update_frequency,
    update_next_run_date,
)
from recurring_orders.services.template_regels import regels_snapshot

if TYPE_CHECKING:
    from orders.models import Order, PickupLocation


@dataclass(frozen=True)
class Ritme:
    """Frequentie zoals `update_frequency` hem kent."""

    frequency: str
    weekday_mask: list[int] = field(default_factory=list)
    interval_days: int | None = None


@dataclass(frozen=True)
class Verandering:
    """Eén onderdeel dat echt veranderde: `afhaalpunt`, `ritme`, `volgende_keer` of `regels`."""

    onderdeel: str
    oud: Any
    nieuw: Any


@dataclass(frozen=True)
class WijzigUitkomst:
    """Wat `wijzig_vaste_bestelling` deed.

    `klaarstaande`: wat er met de klaarstaande bestelling gebeurde bij regels of
    afhaalpunt (None = geen klaarstaande of niets voor hem). `verhuisd` en
    `blijft_staan`: bij een nieuwe volgende keer, zoals `RescheduleOutcome`.
    """

    schedule: OrderSchedule
    veranderingen: list[Verandering]
    klaarstaande: KlaarstaandResultaat | None = None
    verhuisd: Order | None = None
    blijft_staan: Order | None = None
    #: De ActivityLog-regel van deze wijziging (None = niets veranderd); sleutel voor de mail.
    actie_id: int | None = None
    #: Bij "deze en alle volgende" (`levering_scope`): wat er vanaf welke dag geraakt is.
    vanaf: dict[str, Any] | None = None

    @property
    def onderdelen(self) -> list[str]:
        return [v.onderdeel for v in self.veranderingen]


#: Een vaste bestelling die bewust zonder betaalweg loopt (niets te betalen), mag door
#: een wijziging niet iets gaan kosten (vondst 1, "gratis is gratis").
REASON_WIJZIGING_KOST_IETS = gettext_noop(
    "Met deze wijziging kost je vaste bestelling iets, en hij loopt zonder betaling omdat hij "
    "niets kost. Neem contact op met de bakkerij om dit te regelen."
)


def _moet_nul_blijven(schedule: OrderSchedule) -> bool:
    """Loopt deze afspraak bewust zonder betaalweg en kost hij nu niets?"""
    return bool(schedule.zonder_betaalweg_bedoeld) and _bedrag_per_keer(schedule) <= 0


def _toets_nog_nul(schedule: OrderSchedule, bewaak: bool) -> None:
    """Weiger (rollback) als een bewaakte nul-afspraak door de wijziging iets kost."""
    if bewaak and _bedrag_per_keer(schedule) > 0:
        raise InvalidProductForTemplateError(gettext(REASON_WIJZIGING_KOST_IETS))


def _bedrag_per_keer(schedule: OrderSchedule) -> Decimal:
    """Het live bedrag per keer van de afspraak (zelfde rekensom als de mails en de modal)."""
    from recurring_orders.services.mandate_overview import build_schedule_overview

    return build_schedule_overview(schedule, schedule.customer).total


def wijzig_vaste_bestelling(
    schedule: OrderSchedule,
    *,
    regels: list[dict[str, Any]] | None = None,
    locatie: PickupLocation | None = None,
    ritme: Ritme | None = None,
    datum: date | None = None,
    verwacht_order: str | None = None,
    actor_user: Any | None,
    actor_type: str = ActorType.CUSTOMER,
    mail: bool = False,
    regels_op_id: bool = False,
) -> WijzigUitkomst:
    """Wijzig wat is meegegeven, in de volgorde afhaalpunt, ritme, volgende keer, regels.

    Contract:
        - `None` = dat onderdeel niet aanraken; een meegegeven waarde die gelijk is
          aan wat er nu staat telt niet als verandering en raakt niets.
        - Lege regels: `InvalidProductForTemplateError` (minimaal één product).
        - Vaste bestelling met kenmerk ``zonder_betaalweg_bedoeld`` die nu niets kost en
          door deze wijziging iets zou gaan kosten: `InvalidProductForTemplateError`
          met `REASON_WIJZIGING_KOST_IETS` (vangnet, vondst 1).
        - Afspraak niet actief: `InactiveScheduleError`. Dan
          `controleer_verwachte_bestelling` (409, niets opgeslagen).
        - Alles in één transactie: faalt een stap (dag dicht, product niet
          leverbaar, locatie van een andere bakkerij, capaciteit), dan rolt alles
          terug en gaat de fout naar de aanroeper.
        - Geen losse datum-mail (`update_next_run_date(mail=False)`). Met `mail`
          plant hij één mail "Je vaste bestelling is aangepast" na de commit
          (`vaste_bestelling_mail.plan_wijzig_mail`), alleen als er iets veranderde
          (beslissing 2a: elke opslag één mail).
        - Logt `recurring_schedule_changed` met de veranderde onderdelen, alleen als
          er iets veranderde.
    """
    template = _voorwaarden(schedule, regels, verwacht_order)

    from recurring_orders.services.klaarstaande_wijzig import pas_wijziging_toe_op_klaarstaande
    from recurring_orders.services.levering import eerstvolgende_levering
    from recurring_orders.services.regels_voor import weekdagen_met_set
    from recurring_orders.services.template_edit import (
        update_template_lines,
        update_template_location,
    )

    # Welke bestelling de melding beloofde, vastgelegd vóór er iets verandert: na een
    # ritmewissel valt hij anders buiten het venster (koude blik 3 okt, bevinding 4).
    voor = eerstvolgende_levering(schedule)
    doel = voor.doel if voor.doel_aan_te_vullen else None
    oude_next_run = schedule.next_run_date
    eerste_voor = eerste_levering(schedule)
    veranderingen: list[Verandering] = []
    verhuisd: Order | None = None
    blijft_staan: Order | None = None
    nieuw_punt: PickupLocation | None = None
    oud: list[dict[str, Any]] | None = None
    nieuw: list[dict[str, Any]] | None = None
    ritme_wijzigt = ritme is not None and _ritme_van(schedule) != _schoon(ritme)
    gekozen_dag = _gekozen_dag(datum, oude_next_run, ritme_wijzigt=ritme_wijzigt)
    # Vangnet (vondst 1): een afspraak met kenmerk zonder_betaalweg_bedoeld die nu niets
    # kost, mag door deze wijziging niet iets gaan kosten.
    bewaak_nul = _moet_nul_blijven(schedule)
    with transaction.atomic():
        # Vóór datum en ritme: het scherm koos de set bij de volgende levering van nu
        # (koude blik ronde 3, bevinding 1).
        if regels is not None:
            _set_van_volgende_wordt_gedeeld(schedule)
        uitzonderingen_voor = _uitzondering_dagen(schedule)
        if locatie is not None and locatie.pk != template.pickup_location_id:
            oud_punt = template.pickup_location
            update_template_location(
                schedule,
                locatie,
                actor_user=actor_user,
                actor_type=actor_type,
                toepassen_op_klaarstaande=False,
                op_datum=gekozen_dag,
                ritme_volgt=ritme_wijzigt,
            )
            nieuw_punt = locatie
            veranderingen.append(Verandering("afhaalpunt", _naam(oud_punt), locatie.name))
        if ritme is not None and ritme_wijzigt:
            oud_ritme = _ritme_van(schedule)
            # Keuze 1a: wat klaarstaat blijft op zijn dag; een gekozen dag is de
            # eerste keer in het nieuwe ritme (geen verzetstap, die raakte #K).
            update_frequency(
                schedule,
                ritme.frequency,
                list(ritme.weekday_mask),
                ritme.interval_days,
                actor_user=actor_user,
                actor_type=actor_type,
                eerste=gekozen_dag,
            )
            veranderingen.append(Verandering("ritme", oud_ritme, _schoon(ritme)))
        # Alleen als de datum echt anders is dan de volgende keer die de bakker of
        # klant zag, en het ritme niet wisselt (dan is hij de eerste keer, zie boven).
        if gekozen_dag is not None and not ritme_wijzigt:
            uitkomst = update_next_run_date(
                schedule, gekozen_dag, actor_user=actor_user, actor_type=actor_type, mail=False
            )
            verhuisd, blijft_staan = uitkomst.moved_order, uitkomst.stuck_order
        oud_klaar: list[dict[str, Any]] | None = None
        if regels is not None:
            snapshot = regels_snapshot(template)
            if not _zelfde_regels(snapshot, regels, op_id=regels_op_id):
                # Wat er op de dag van de klaarstaande gold, vóór de sets wijken: daar
                # rekent die bestelling het verschil mee uit (bevinding 3).
                oud_klaar = _regels_op_dag_van(schedule, doel)
                dagsets = weekdagen_met_set(template.lines.all())
                update_template_lines(
                    schedule,
                    regels,
                    actor_user=actor_user,
                    actor_type=actor_type,
                    toepassen_op_klaarstaande=False,
                    regels_op_id=regels_op_id,
                )
                _geheel_vervangt_dagsets(schedule)
                oud, nieuw = snapshot, regels_snapshot(template)
                veranderingen.append(Verandering("regels", oud, nieuw))
                if dagsets:
                    veranderingen.append(Verandering("dagsets_vervallen", dagsets, None))
        _toets_nog_nul(schedule, bewaak_nul)
        klaarstaande = pas_wijziging_toe_op_klaarstaande(
            schedule,
            doel,
            locatie=nieuw_punt,
            oud=oud_klaar if oud_klaar is not None else oud,
            nieuw=nieuw,
            actor_user=actor_user,
            actor_type=actor_type,
        )
        veranderingen += _leverdag_veranderingen(schedule, eerste_voor, oude_next_run)
        # COMMIT_15: wat de services hierboven aan uitzonderingen opruimden, noemen we.
        vervallen = sorted(uitzonderingen_voor - _uitzondering_dagen(schedule))
        if vervallen:
            veranderingen.append(
                Verandering("uitzondering_vervallen", [d.isoformat() for d in vervallen], None)
            )
        actie_id = _log(schedule, veranderingen, actor_user, actor_type) if veranderingen else None
        resultaat = WijzigUitkomst(
            schedule=schedule,
            veranderingen=veranderingen,
            klaarstaande=klaarstaande,
            verhuisd=verhuisd,
            blijft_staan=blijft_staan,
            actie_id=actie_id,
        )
        if mail and veranderingen:
            from recurring_orders.services.vaste_bestelling_mail import plan_wijzig_mail

            plan_wijzig_mail(resultaat, door_bakkerij=actor_type == ActorType.STAFF)
    return resultaat


def _uitzondering_dagen(schedule: OrderSchedule) -> set[date]:
    """De datums met een open keuze van de klant (vóór/na de wijziging), om te melden.

    Alleen komende eenmalig-anders-dagen, niet toegepast, niet door de generator
    afgehandeld en geen vastgezette `behoud`-dag (koude blik Fase B, 2, 7 en ronde 3).
    """
    from django.utils import timezone

    from recurring_orders.models import SOORT_AFWIJKEND, ScheduleRunException

    return set(
        ScheduleRunException.objects.for_tenant(schedule.tenant)
        .filter(
            schedule=schedule,
            toegepast_op_order__isnull=True,
            afgehandeld_op__isnull=True,
            behoud=False,
            # Alleen eenmalig anders: een overgeslagen dag die wegvalt levert hoe dan ook
            # niets, dus geen "vervalt" in mail of toast (koude blik ronde 3, bevinding 2).
            soort=SOORT_AFWIJKEND,
            run_date__gte=timezone.localdate(),
        )
        .values_list("run_date", flat=True)
    )


def _set_van_volgende_wordt_gedeeld(schedule: OrderSchedule) -> None:
    """Heeft elke dag een eigen set, dan wordt die van de volgende levering het geheel.

    De gedeelde regels gelden dan op geen enkele dag; het wijzigscherm toont de set van
    de volgende keer (`regels_voor.geheel_bron`) met de ids van die regels. Door die set
    gedeeld te maken kloppen de ids bij het koppelen (koude blik ronde 2, bevinding 2).
    Verandert geen enkele levering: die dag had al precies deze regels.
    """
    # audit: geen gebruikersactie - voorbereiding binnen wijzig_vaste_bestelling, dat zelf logt
    from recurring_orders.models import ScheduleTemplateLine
    from recurring_orders.services.regels_voor import geheel_bron

    template = schedule.template
    if template is None:
        return
    alle = list(template.lines.all())
    bron = geheel_bron(schedule, alle)
    if not bron or bron[0].weekday is None:
        return
    weekday = int(bron[0].weekday)
    ScheduleTemplateLine.objects.filter(template=template, weekday__isnull=True).delete()
    ScheduleTemplateLine.objects.filter(template=template, weekday=weekday).update(weekday=None)


def _regels_op_dag_van(schedule: OrderSchedule, order: Order | None) -> list[dict[str, Any]] | None:
    """De vaste regels op de leverdag van `order` als die dag een eigen set heeft, anders None."""
    from recurring_orders.services.template_regels import regels_snapshot

    template = schedule.template
    if order is None or template is None or order.fulfilment_date is None:
        return None
    weekday = order.fulfilment_date.weekday()
    if not template.lines.filter(weekday=weekday).exists():
        return None
    return regels_snapshot(template, weekday)


def _geheel_vervangt_dagsets(schedule: OrderSchedule) -> None:
    """Een wijziging van de hele vaste bestelling geldt overal (koude blik Fase B, 7).

    Vastgezette `behoud`-dagen (van "deze en alle volgende") en weekdag-sets wijken:
    anders veranderen die leveringen niet mee terwijl de mail "aangepast" zegt.
    Eenmalige keuzes van de klant (overslaan, eenmalig anders) blijven staan.
    """
    # audit: geen gebruikersactie - onderdeel van wijzig_vaste_bestelling, dat zelf logt
    from recurring_orders.models import ScheduleRunException, ScheduleTemplateLine

    ScheduleRunException.objects.for_tenant(schedule.tenant).filter(
        schedule=schedule, behoud=True, toegepast_op_order__isnull=True
    ).delete()
    if schedule.template is not None:
        ScheduleTemplateLine.objects.filter(
            template=schedule.template, weekday__isnull=False
        ).delete()


def eerste_levering(schedule: OrderSchedule) -> date:
    """De vroegste echte levering: een klaarstaande bestelling of de volgende run.

    Niet `eerstvolgende_levering`: die kijkt in een venster tot de volgende run, en
    na een ritmewissel naar een eerdere dag viel een klaarstaande bestelling daar
    buiten, waarna de mail zei dat hij verviel (koude blik ronde 2, B).
    """
    from recurring_orders.services.levering import klaarstaande_links
    from recurring_orders.services.order_link import afhaaldag

    dagen = [afhaaldag(link) for link in klaarstaande_links(schedule)]
    # `volgende_levering`, niet `next_run_date`: dat kan een overgeslagen dag zijn.
    return min([*dagen, schedule.volgende_levering])


def _leverdag_veranderingen(
    schedule: OrderSchedule, oude_levering: date, oude_next_run: date
) -> list[Verandering]:
    """De echte eerstvolgende levering, voor en na (koude blik 3 okt, bevinding 3).

    Niet de gevraagde datum: blijft een bestelling die al in de bakkerij zit op zijn
    dag, dan komt er op de gevraagde dag niets. Verandert de levering niet maar
    schuift de afspraak daarna wel op, dan wordt dat "daarna".
    """
    schedule.refresh_from_db(fields=["next_run_date"])
    na = eerste_levering(schedule)
    if na != oude_levering:
        return [Verandering("volgende_keer", oude_levering, na)]
    if schedule.next_run_date != oude_next_run:
        return [Verandering("daarna", oude_next_run, schedule.next_run_date)]
    return []


def _voorwaarden(
    schedule: OrderSchedule, regels: list[dict[str, Any]] | None, verwacht_order: str | None
) -> Any:
    """Fail-closed vóór er iets verandert; geeft de template terug."""
    if not schedule.is_active:
        raise InactiveScheduleError(f"Schedule {schedule.pk} is niet actief; reactiveer eerst.")
    if regels is not None and not regels:
        raise InvalidProductForTemplateError(
            gettext("Een vaste bestelling heeft minimaal één product.")
        )
    controleer_verwachte_bestelling(schedule, verwacht_order)
    if schedule.template is None:
        raise ValueError(f"Schedule {schedule.pk} heeft geen ScheduleTemplate.")
    return schedule.template


def _gekozen_dag(datum: date | None, oude_next_run: date, *, ritme_wijzigt: bool) -> date | None:
    """De dag die de bakker of klant zelf koos, of None.

    Bij een ritmewissel telt elke meegestuurde dag als keuze voor de eerste keer
    (de schermen sturen hem dan alleen als hij is aangeraakt); anders alleen als
    hij anders is dan wat op het scherm stond (koude blik ronde 4, bevinding 5).
    """
    if ritme_wijzigt:
        return datum
    return datum if datum is not None and datum != oude_next_run else None


def _naam(locatie: PickupLocation | None) -> str:
    return locatie.name if locatie is not None else ""


def _schoon(ritme: Ritme) -> Ritme:
    """Zoals `update_frequency` hem opslaat: mask en interval alleen waar ze gelden."""
    from recurring_orders.models import FREQUENCY_CUSTOM_INTERVAL, FREQUENCY_SPECIFIC_WEEKDAYS

    return Ritme(
        frequency=ritme.frequency,
        weekday_mask=(
            sorted(ritme.weekday_mask) if ritme.frequency == FREQUENCY_SPECIFIC_WEEKDAYS else []
        ),
        interval_days=ritme.interval_days if ritme.frequency == FREQUENCY_CUSTOM_INTERVAL else None,
    )


def _ritme_van(schedule: OrderSchedule) -> Ritme:
    return _schoon(
        Ritme(schedule.frequency, list(schedule.weekday_mask or []), schedule.interval_days)
    )


def _zelfde_regels(
    oud: list[dict[str, Any]], gevraagd: list[dict[str, Any]], *, op_id: bool = False
) -> bool:
    """Of `gevraagd` niets verandert aan `oud` (zelfde koppeling als `nieuwe_regels`)."""
    from recurring_orders.services.template_regels import koppel

    if len(oud) != len(gevraagd):
        return False
    per_id = {int(r["id"]): r for r in oud}
    koppeling = koppel(oud, gevraagd, op_id=op_id)
    if any(regel_id is None for regel_id, _v in koppeling):
        return False
    for regel_id, vraag in koppeling:
        assert regel_id is not None
        bestaand = per_id[regel_id]
        if int(vraag["quantity"]) != bestaand["quantity"]:
            return False
        if "selected_option_ids" in vraag and sorted(
            {int(i) for i in vraag["selected_option_ids"]}
        ) != sorted(bestaand["option_ids"]):
            return False
        if (
            "custom_text" in vraag
            and (vraag["custom_text"] or "").strip() != bestaand["custom_text"]
        ):
            return False
    return True


def _log(
    schedule: OrderSchedule, veranderingen: list[Verandering], actor_user: Any, actor_type: str
) -> int:
    from core.services.activity_log import log_activity

    return log_activity(
        tenant=schedule.tenant,
        actor=actor_user,
        action="recurring_schedule_changed",
        target_type="order_schedule",
        target_id=schedule.pk,
        target_label=str(schedule.customer),
        changes={
            "onderdelen": [v.onderdeel for v in veranderingen],
            "door": "medewerker" if actor_type == ActorType.STAFF else "klant",
        },
    ).pk

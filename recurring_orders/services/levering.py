"""Welke levering raakt een knop op de kaart: de enige bron.

Eenmalig toevoegen, Sla over, Pauzeer, Stoppen en Wijzig vragen allemaal
hetzelfde: gaat het om een bestelling die al klaarstaat, en mag die nog
veranderen? Die vraag hoort één antwoord te hebben, anders zegt de kaart
"donderdag" terwijl de knop "de week erna" doet (PLAN_EENMALIG_IN_KLAARSTAANDE_
BESTELLING). Deze module leest alleen; hij muteert niets.

States (UI-anker):
- A: er staat nog niets klaar, de eerstvolgende levering is de geplande run.
- B: er staat een bestelling klaar en die is nog te wijzigen.
- C: er staat een bestelling klaar en die ligt vast (cutoff voorbij of status).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING, Literal

from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext_noop

from recurring_orders.models import ScheduleOrderLink
from recurring_orders.services.order_link import VERVALLEN_ORDER_STATUSSEN, afhaaldag

if TYPE_CHECKING:
    from core.models import Tenant
    from orders.models import Order
    from recurring_orders.models import OrderSchedule

State = Literal["A", "B", "C"]

# Klantmelding: de msgid staat hier, vertaald wordt bij het weigeren (61T028).
VERANDERD_MELDING = gettext_noop(
    "Er is intussen iets veranderd aan deze levering, bijvoorbeeld omdat de besteltijd "
    "voorbij is. Er is niets aangepast. Sluit dit venster en kijk opnieuw."
)


class LeveringVeranderdError(Exception):
    """De bevestiging toonde iets anders dan de server nu zou doen; er verandert niets."""


@dataclass(frozen=True)
class Levering:
    """De eerstvolgende levering van een vaste bestelling.

    `datum` is de echte afhaal- of bezorgdag. `order` is de klaarstaande
    bestelling, of None als er nog niets gemaakt is. `te_wijzigen` volgt
    `OrderEditService.can_edit` (status, klant-cutoff, lopende bijbetaling).
    `aan_te_vullen` is `te_wijzigen` zonder online betaling: een Mollie-order
    vraagt om bijbetalen en dat kan de kaart niet. `wijzigen_tot` is het moment
    waarop de cutoff ingaat (exclusief), of None zonder tijdsgrens.
    `volgende_run` is de run die de generator nog moet maken.

    `doel` is de eerste klaarstaande bestelling die nog te wijzigen is, ook als
    `order` zelf al vastligt: op de afhaaldag staat de bestelling van volgende
    week al klaar, en die bedoelen Eenmalig toevoegen, Sla over en Wijzig dan
    (koude blik, 29 sep 2026). `doel_aan_te_vullen` sluit online betaald uit.
    """

    datum: date
    order: Order | None
    te_wijzigen: bool
    aan_te_vullen: bool
    wijzigen_tot: datetime | None
    volgende_run: date
    doel: Order | None = None
    doel_datum: date | None = None
    doel_aan_te_vullen: bool = False

    @property
    def state(self) -> State:
        if self.order is None:
            return "A"
        return "B" if self.te_wijzigen else "C"


def wijzigen_tot(
    pickup_date: date, cutoff_time: time | None, order_cutoff_days: int
) -> datetime | None:
    """Het moment waarop de klant-cutoff voor deze afhaaldag ingaat.

    Contract: exact de grens van `orders.services.cutoff.is_cutoff_passed`.
    Daar geldt een afhaaldag als verstreken zodra `now.date() + dagen` (plus
    een dag vanaf `cutoff_time`) er voorbij is; de laatste minuut is dus de
    dag `pickup_date - dagen` vlak voor `cutoff_time`. Zonder `cutoff_time`
    is er geen tijdsgrens: None.
    """
    if cutoff_time is None:
        return None
    dag = pickup_date - timedelta(days=order_cutoff_days)
    return timezone.make_aware(datetime.combine(dag, cutoff_time))


def wijzigen_tot_voor(order: Order) -> datetime | None:
    """Tot wanneer de klant deze klaarstaande bestelling nog kan veranderen.

    Contract: de strengste van twee grenzen op de afhaal- of bezorgdag. De cutoff
    van de bakkerij is wat `OrderEditService.can_edit` op Mijn bestellingen toetst;
    de cutoff van de klant (prijscategorie, account) is wat de checkout toetst.
    Zonder de klantgrens kon een klant met langere besteltijd (Salie: 3 dagen) via
    de kaart nog iets aan een levering toevoegen die de checkout al weigerde (koude
    blik ronde 4, besluit 3a). None zonder leverdag of zonder cutoff-tijd.
    """
    from accounts.utils import account_for_customer
    from pricing.services import get_effective_cutoff

    dag = order.fulfilment_date
    if dag is None:
        return None
    grenzen = [get_effective_cutoff(order.tenant)]
    klant = order.customer
    if klant is not None:
        grenzen.append(
            get_effective_cutoff(order.tenant, klant.price_category, account_for_customer(klant))
        )
    momenten = [wijzigen_tot(dag, g.cutoff_time, g.order_cutoff_days) for g in grenzen]
    geldig = [moment for moment in momenten if moment is not None]
    return min(geldig) if geldig else None


def levering_te_wijzigen(order: Order, now: datetime | None = None) -> bool:
    """Mag de klant deze klaarstaande bestelling nog veranderen?

    Contract: `OrderEditService.can_edit` (status, cutoff op de afhaaldag, lopende
    bijbetaling), plus de grens van `wijzigen_tot_voor` op de afhaal- én bezorgdag.
    Een herhaal-bezorgorder heeft geen `pickup_date`; `can_edit` slaat de cutoff
    dan over, en zonder deze aanvulling kon een klant een bezorging nog aanvullen,
    wijzigen of annuleren terwijl hij al in de bus zat (koude blik, 29 sep 2026).
    """
    from orders.services.order_edit import OrderEditService

    if not OrderEditService.can_edit(order, now):
        return False
    tot = wijzigen_tot_voor(order)
    return tot is None or (now or timezone.now()) < tot


def mag_vervallen(order: Order, now: datetime | None = None) -> bool:
    """Mag Stoppen, Sla over of Pauzeer deze klaarstaande bestelling annuleren?

    Contract: alleen als hij nog te wijzigen is (`levering_te_wijzigen`) en er nog
    geen geld voor ontvangen is. Annuleren gebeurt zonder terugbetaling; een
    betaalde order gaat daarom altijd door (besluit 29 sep 2026). De toets is
    de betaling zelf (`amount_paid`), niet de betaalwijze: een Mollie-order die nog
    niet betaald is mag wel vervallen (koude blik ronde 3).
    """
    return not al_betaald(order) and levering_te_wijzigen(order, now)


def al_betaald(order: Order) -> bool:
    """Is er al geld voor deze order ontvangen (een betaling met status paid)?"""
    return order.amount_paid > 0


def _levering_uit(
    schedule: OrderSchedule,
    links: Iterable[ScheduleOrderLink],
    overgeslagen: set[date] | None = None,
) -> Levering:
    """Kies uit de klaarstaande links de eerstvolgende levering voor dit schedule.

    Een klaarstaande bestelling telt alleen als hij niet later ligt dan de
    geplande run; anders komt die geplande run eerst. Een overgeslagen geplande
    run telt niet (`overgeslagen.volgende_niet_overgeslagen`, COMMIT_18).
    """
    from recurring_orders.services.overgeslagen import volgende_niet_overgeslagen

    volgende = volgende_niet_overgeslagen(schedule, schedule.next_run_date, overgeslagen)
    kandidaten = sorted(
        (
            link
            for link in links
            if link.order.status not in VERVALLEN_ORDER_STATUSSEN
            # Niet in het verleden: een naar gisteren verzette bestelling is geleverd of
            # niet opgehaald, geen "Volgende" meer (koude blik ronde 4).
            and timezone.localdate() <= afhaaldag(link) <= volgende
        ),
        key=lambda link: (afhaaldag(link), link.run_date),
    )
    eerste = kandidaten[0] if kandidaten else None
    doel = next((link for link in kandidaten if levering_te_wijzigen(link.order)), None)
    if eerste is None:
        return Levering(
            datum=volgende,
            order=None,
            te_wijzigen=True,
            aan_te_vullen=True,
            wijzigen_tot=None,
            volgende_run=volgende,
        )
    order = eerste.order
    te_wijzigen = levering_te_wijzigen(order)
    tot = wijzigen_tot_voor(order)
    return Levering(
        datum=afhaaldag(eerste),
        order=order,
        te_wijzigen=te_wijzigen,
        aan_te_vullen=te_wijzigen and order.payment_method != "mollie",
        wijzigen_tot=tot,
        volgende_run=volgende,
        doel=doel.order if doel else None,
        doel_datum=afhaaldag(doel) if doel else None,
        doel_aan_te_vullen=doel is not None and doel.order.payment_method != "mollie",
    )


def _klaarstaande_links(tenant: Tenant, schedule_ids: list[int]) -> list[ScheduleOrderLink]:
    """Eén query: klaarstaande links vanaf vandaag voor deze schedules, met order en tenant.

    Zelfde grens als `template_edit.klaarstaande_afhalen`: vanaf vandaag op
    ritmedag, vervallen orders vallen in `_levering_uit` af.
    """
    return list(
        ScheduleOrderLink.objects.filter(
            _vanaf_vandaag(),
            schedule__tenant=tenant,
            schedule_id__in=schedule_ids,
        ).select_related(*_LINK_RELATIES)
    )


# Order met alles wat `wijzigen_tot_voor` leest, zodat de kaart per schedule geen
# extra queries doet voor de klant-cutoff.
_LINK_RELATIES = (
    "order",
    "order__tenant",
    "order__pickup_location",
    "order__customer__price_category",
    "order__customer__customeraccount",
)


def _vanaf_vandaag() -> Q:
    """Links waarvan de ritmedag óf de echte leverdag vandaag of later is.

    Een bestelling die de bakker of klant verzette, heeft een ritmedag in het
    verleden en een leverdag in de toekomst; die staat nog klaar (koude blik
    ronde 3). Welke echt telt beslist `afhaaldag` daarna.
    """
    vandaag = timezone.localdate()
    return (
        Q(run_date__gte=vandaag)
        | Q(order__pickup_date__gte=vandaag)
        | Q(order__delivery_date__gte=vandaag)
    )


def klaarstaande_links(schedule: OrderSchedule) -> list[ScheduleOrderLink]:
    """De bestellingen van dit schedule die nog komen, op echte leverdag gesorteerd.

    Contract: niet vervallen (geannuleerd, mislukt, terugbetaald) en een leverdag
    vandaag of later. Eén query. Voor Stoppen en de pauze-preview.
    """
    links = [
        link
        for link in ScheduleOrderLink.objects.filter(
            _vanaf_vandaag(), schedule=schedule, schedule__tenant=schedule.tenant
        ).select_related(*_LINK_RELATIES)
        if link.order.status not in VERVALLEN_ORDER_STATUSSEN
        and afhaaldag(link) >= timezone.localdate()
    ]
    return sorted(links, key=lambda link: (afhaaldag(link), link.run_date))


def eerstvolgende_levering(schedule: OrderSchedule) -> Levering:
    """De levering die een knop op de kaart van dit schedule raakt."""
    from recurring_orders.services.overgeslagen import overgeslagen_dagen

    links = _klaarstaande_links(schedule.tenant, [schedule.pk])
    return _levering_uit(schedule, links, overgeslagen_dagen(schedule))


def leveringen_voor(schedules: list[OrderSchedule], tenant: Tenant) -> dict[int, Levering]:
    """Bulk-variant voor de kaartpagina: één query voor alle schedules samen.

    Returns: {schedule_id: Levering}. Schedules van een andere tenant tellen
    niet mee (de query scoopt op `schedule__tenant`).
    """
    from recurring_orders.services.overgeslagen import overgeslagen_dagen, zet_overgeslagen

    per_schedule: dict[int, list[ScheduleOrderLink]] = {s.pk: [] for s in schedules}
    for link in _klaarstaande_links(tenant, list(per_schedule)):
        per_schedule[link.schedule_id].append(link)
    # Hoogstens één query voor alle overgeslagen dagen (0 als de view ze al ophaalde).
    zet_overgeslagen(schedules, tenant)
    return {s.pk: _levering_uit(s, per_schedule[s.pk], overgeslagen_dagen(s)) for s in schedules}


def nieuwe_extra_landt_op(
    schedule: OrderSchedule, levering: Levering, *, gaat_mee_met: date | None = None
) -> date:
    """De dag waarop een extra die de klant nu toevoegt meegaat.

    Contract: dezelfde keuze als `add_extra_line` maakt. Is de klaarstaande
    bestelling aan te vullen (state B, niet online betaald), dan die dag; anders
    de run waar een open extra aan hangt (`extra_gaat_mee_met`). Geef
    `gaat_mee_met` mee als de beller die al uitrekende (geen tweede query).
    """
    from recurring_orders.services.extra_lines import extra_gaat_mee_met

    if levering.doel is not None and levering.doel_aan_te_vullen and levering.doel_datum:
        return levering.doel_datum
    return gaat_mee_met if gaat_mee_met is not None else extra_gaat_mee_met(schedule)

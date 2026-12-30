"""Sla over raakt de eerstvolgende levering (PLAN_EENMALIG_IN_KLAARSTAANDE_BESTELLING, beslissing 3).

Klanten bedoelen met "overslaan" de eerstvolgende levering, niet de run daarna.
Staat die al klaar en is hij nog te wijzigen, dan wordt precies die bestelling
geannuleerd en blijft `next_run_date` staan. Ligt hij vast of is er nog niets
gemaakt, dan slaat Sla over de geplande run over, zoals altijd. De preview zegt
vooraf welke het wordt; de klik beslist opnieuw onder een grendel.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Any, Literal

from django.db import IntegrityError, transaction
from django.utils.translation import gettext

from recurring_orders.models import OrderSchedule, ScheduleExtraLine
from recurring_orders.schedule_helpers import first_run_after
from recurring_orders.services.levering import (
    VERANDERD_MELDING,
    Levering,
    LeveringVeranderdError,
    eerstvolgende_levering,
)

if TYPE_CHECKING:
    from orders.models import Order

Soort = Literal["klaarstaand", "run"]


@dataclass(frozen=True)
class SkipDoel:
    """Wat Sla over nu zou doen.

    `soort` "klaarstaand": `order` wordt geannuleerd, `datum` is zijn afhaaldag,
    `volgende` blijft de geplande run. `soort` "run": de run op `datum` vervalt,
    `volgende` is de run erna; `vast` is dan een eventuele klaarstaande bestelling
    die niet meer over te slaan is (E2).
    """

    soort: Soort
    datum: date
    volgende: date
    order: Order | None
    vast: Order | None
    levering: Levering


def _run_erna(schedule: OrderSchedule, van: date) -> date:
    """De eerste geplande run na `van` die niet overgeslagen is (COMMIT_18)."""
    from recurring_orders.services.overgeslagen import volgende_niet_overgeslagen

    erna = first_run_after(
        frequency=schedule.frequency,
        weekday_mask=list(schedule.weekday_mask or []),
        interval_days=schedule.interval_days,
        from_date=van,
        until_date=van,
    )
    return volgende_niet_overgeslagen(schedule, erna)


def _volgende_na_annuleren(schedule: OrderSchedule, order: Order) -> date:
    """De geplande run na het annuleren van `order`.

    Hoort de order bij de run van `next_run_date` zelf (of later), dan moet die
    run ook voorbij: een geannuleerde order dekt zijn dag niet meer, en de
    generator zou hem anders opnieuw maken.
    """
    from recurring_orders.models import ScheduleOrderLink
    from recurring_orders.services.order_link import afhaaldag

    link = ScheduleOrderLink.objects.filter(schedule=schedule, order=order).first()
    if link is None:
        return schedule.next_run_date
    # Ook een verzette bestelling die óp de geplande run ligt: na annuleren dekt hij die
    # dag niet meer en maakt de generator hem opnieuw (koude blik ronde 3).
    grens = max(link.run_date, afhaaldag(link))
    if schedule.next_run_date <= grens:
        return _run_erna(schedule, grens)
    return schedule.next_run_date


def bepaal_skip(schedule: OrderSchedule) -> SkipDoel:
    """Welke levering Sla over nu raakt. Leest alleen."""
    levering = eerstvolgende_levering(schedule)
    # Doel = eerste klaarstaande die nog te wijzigen is; ligt de eerste al vast, dan
    # is dat de bestelling van de week erna (koude blik, 29 sep 2026).
    # Vast = de eerste als die niet (meer) mag vervallen: cutoff voorbij of online
    # betaald (annuleren betaalt niets terug, koude blik ronde 2).
    from recurring_orders.services.levering import mag_vervallen

    vast = (
        levering.order if levering.order is not None and not mag_vervallen(levering.order) else None
    )
    if (
        levering.doel is not None
        and levering.doel_datum is not None
        and mag_vervallen(levering.doel)
    ):
        return SkipDoel(
            soort="klaarstaand",
            datum=levering.doel_datum,
            volgende=_volgende_na_annuleren(schedule, levering.doel),
            order=levering.doel,
            vast=vast,
            levering=levering,
        )
    # De geplande run die nog niet overgeslagen is (COMMIT_18): nooit dubbel overslaan.
    return SkipDoel(
        soort="run",
        datum=levering.volgende_run,
        volgende=_run_erna(schedule, levering.volgende_run),
        order=None,
        vast=vast or levering.doel,
        levering=levering,
    )


def _heropen_extras(order: Order) -> None:
    """Extra's in de geannuleerde bestelling schuiven mee naar de volgende keer (beslissing 1).

    Bestaat er al een open extra voor hetzelfde product, dan telt het aantal
    op (hoogstens 20), zoals een tweede keer kiezen ook doet.
    """
    from recurring_orders.models import EXTRA_LINE_MAX_QUANTITY

    for extra in ScheduleExtraLine.objects.for_tenant(order.tenant).filter(consumed_order=order):
        open_extra = (
            ScheduleExtraLine.objects.for_tenant(order.tenant)
            .select_for_update()
            .filter(schedule=extra.schedule, product=extra.product, consumed_at__isnull=True)
            .first()
        )
        if open_extra is not None:
            open_extra.quantity = min(open_extra.quantity + extra.quantity, EXTRA_LINE_MAX_QUANTITY)
            open_extra.save(update_fields=["quantity"])
            extra.delete()
            continue
        extra.consumed_at = None
        extra.consumed_order = None
        extra.consumed_order_line = None
        try:
            with transaction.atomic():
                extra.save(update_fields=["consumed_at", "consumed_order", "consumed_order_line"])
        except IntegrityError:
            # Gelijktijdig kwam er toch een open regel bij; die wint, deze vervalt.
            extra.delete()


def sla_klaarstaande_over(
    schedule: OrderSchedule,
    *,
    actor_user: Any | None,
    actor_type: str | None,
    verwacht_datum: date | None = None,
) -> date | None:
    """Annuleer de klaarstaande bestelling als Sla over die bedoelt; anders None.

    Contract: onder een grendel (schedule, dan order) opnieuw `bepaal_skip` en
    `can_edit`. Alleen bij soort "klaarstaand": order geannuleerd zonder
    per-order-mail, extra's heropend, één
    bevestiging met de overgeslagen dag. Returns de overgeslagen dag, of None
    als de gewone skip van de geplande run moet volgen. Hoorde de order bij de
    run van `next_run_date` zelf, dan schuift die één run door.
    """
    from core.services.activity_log import log_activity
    from orders.models import Order as OrderModel
    from orders.services.order_cancel import OrderCancelService
    from recurring_orders.services.create import _enqueue_pause_confirmation
    from recurring_orders.services.levering import mag_vervallen

    with transaction.atomic():
        OrderSchedule.objects.for_tenant(schedule.tenant).select_for_update().get(pk=schedule.pk)
        doel = bepaal_skip(schedule)
        if verwacht_datum is not None and doel.datum != verwacht_datum:
            # De bevestiging beloofde een andere levering; niets doen (koude blik 6).
            raise LeveringVeranderdError(gettext(VERANDERD_MELDING))
        if doel.soort != "klaarstaand" or doel.order is None:
            return None
        order = (
            OrderModel.objects.for_tenant(schedule.tenant)
            .select_for_update()
            .filter(pk=doel.order.pk, schedule_link__schedule=schedule)
            .first()
        )
        if order is None or not mag_vervallen(order):
            if verwacht_datum is not None:
                raise LeveringVeranderdError(gettext(VERANDERD_MELDING))
            return None
        OrderCancelService().cancel(
            order, actor=actor_user, reason="Levering overgeslagen", notify_customer=False
        )
        _heropen_extras(order)
        if doel.volgende != schedule.next_run_date:
            from core.models.audit_log import ActorType
            from recurring_orders.services.audit import log_next_run_date_changed

            oud = schedule.next_run_date
            schedule.next_run_date = doel.volgende
            schedule.save(update_fields=["next_run_date", "updated_at"])
            log_next_run_date_changed(
                schedule=schedule,
                old_date=oud,
                new_date=doel.volgende,
                actor_user=actor_user,
                actor_type=actor_type or ActorType.SYSTEM,
            )
        log_activity(
            tenant=schedule.tenant,
            actor=actor_user,
            action="recurring_order_cancelled_by_skip",
            target_type="order",
            target_id=order.pk,
            target_label=order.order_number or "",
            changes={"overgeslagen": doel.datum.isoformat(), "actor_type": actor_type or ""},
        )
        _enqueue_pause_confirmation(
            schedule,
            doel.volgende,
            idempotency_key=f"recurring-skip-order:{schedule.pk}:{order.pk}",
            overgeslagen=doel.datum,
        )
    return doel.datum

"""Doorschuiven van een herhaalafspraak die op een gesloten dag staat.

De cron sloeg een run over als `next_run_date` op een gesloten dag viel en liet
de datum staan, in de aanname dat de afspraak vanzelf weer opgepakt zou worden
zodra de sluiting voorbij was. Die aanname klopt niet: de sluiting beweegt niet
weg van die datum, dus de skip-tak vuurt eeuwig en de afspraak genereert nooit
meer een order. Deze service verzet de datum in plaats daarvan naar de eerste
afhaal ná de sluiting.

Bewust GEEN capaciteitsvalidatie (anders dan `update_next_run_date`): een volle
doeldag zou de deadlock in een nieuwe vorm terugbrengen. Het cron-pad moet altijd
kunnen doorschuiven; een mens aan de knop (het herstel-commando) gebruikt wel de
valideerde route.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import TYPE_CHECKING

from django.db import transaction
from django.utils import timezone

from announcements.services import blocking_period_end_for
from core.logging import get_logger
from notifications.email_queue.enqueue import enqueue
from recurring_orders.schedule_helpers import first_run_after
from recurring_orders.services.audit import log_next_run_date_changed

if TYPE_CHECKING:
    from orders.models import PickupLocation
    from recurring_orders.models import OrderSchedule

logger = get_logger(__name__)

# Hoeveel losse sluitingsblokken we achter elkaar overbruggen. Overlappende
# sluitingen kosten samen één sprong (`blocking_period_end_for` geeft de verste
# einddatum); alleen niet-overlappende blokken kosten elk een eigen sprong.
# Twaalf blokken achter elkaar is al buiten elk realistisch bakkersjaar.
MAX_CLOSURE_HOPS = 12


def shift_past_closure(schedule: OrderSchedule) -> date | None:
    """Verzet `next_run_date` naar de eerste afhaal ná de sluiting die hem raakt.

    Waarheids-contract:

    - Staat de afspraak op een OPEN dag, dan gebeurt er niets en komt `None`
      terug. De caller kan dus veilig altijd aanroepen.
    - Komt er een datum terug, dan is die weggeschreven op de schedule EN
      vastgelegd in `core.AuditLog` (`next_run_date_changed`, actor = systeem).
    - Aansluitende sluitingen worden in één aanroep overbrugd.
    - De nieuwe datum ligt NOOIT vóór vandaag. Een afspraak die al maanden
      vaststaat op een gesloten dag zou anders doorschuiven naar een datum die
      zelf ook al voorbij is, en die datum belandt in de klantmail.
    - Fail-closed: lukt het doorschuiven niet (kapotte frequentie-config,
      iteratie-limiet, ontbrekend sjabloon), dan blijft de datum staan, komt er
      `None` terug en staat er een logregel. Beter een gemiste run dan een order
      op een gesloten dag.
    - Werkt voor allebei de vormen. Let op het verschil tussen de twee soorten
      "geen locatie", want dat is precies het onderscheid dat een volgende
      sessie per ongeluk gladstrijkt. Een BEZORGafspraak heeft geen afhaalpunt
      en hoort dat ook niet te hebben; `None` is daar een geldige waarde die
      `blocking_period_end_for` leest als "alleen tenantbrede sluitingen
      tellen". Geen SJABLOON betekent dat er sowieso geen order kan komen, en
      dan verzetten we niets. Een afhaalsjabloon zonder afhaalpunt bestaat niet
      meer: de CheckConstraint uit migratie 0012 verbiedt die vorm.
    - Genereert zelf geen order: de nieuwe datum kan ver buiten het
      lead-time-venster liggen.
    - De klant krijgt precies EEN mail per verschuiving: pas na de hele lus,
      met de eindtoestand, en met een idempotency-key op (schedule, nieuwe
      datum). De cron draait per kwartier en raakt echte mensen; die key is het
      enige wat tussen de klant en een mail-kraan staat.
    """
    template = schedule.template
    if template is None:
        logger.warning(
            "recurring_schedule_closure_shift_no_template",
            extra={"tenant": schedule.tenant.slug, "schedule_id": schedule.id},
        )
        return None
    location = template.pickup_location

    old_date = schedule.next_run_date
    new_date = _first_open_run_date(schedule, location)
    if new_date is None or new_date == old_date:
        return None

    with transaction.atomic():
        schedule.next_run_date = new_date
        schedule.save(update_fields=["next_run_date", "updated_at"])
        log_next_run_date_changed(schedule=schedule, old_date=old_date, new_date=new_date)
        # De sluiting gaat voor: een uitzondering op de gesloten dag vervalt.
        from recurring_orders.services.generate_uitzondering import vervalt_door_sluiting

        uitzondering_vervallen = vervalt_door_sluiting(schedule, old_date)
        from recurring_orders.services.uitzondering_opruimen import ruim_uitzonderingen_op

        vervallen = ([old_date] if uitzondering_vervallen else []) + ruim_uitzonderingen_op(
            schedule
        ).dagen

    logger.info(
        "recurring_schedule_shifted_past_closure",
        extra={
            "tenant": schedule.tenant.slug,
            "schedule_id": schedule.id,
            "old_run_date": old_date.isoformat(),
            "new_run_date": new_date.isoformat(),
            "uitzondering_vervallen": uitzondering_vervallen,
        },
    )
    _notify_customer_of_shift(schedule, old_date, new_date, vervallen=vervallen)
    return new_date


def _notify_customer_of_shift(
    schedule: OrderSchedule,
    closed_date: date,
    new_date: date,
    *,
    vervallen: list[date] | None = None,
) -> None:
    """Laat de klant EEN keer weten dat zijn vaste bestelling opschuift.

    Buiten de transactie van de verschuiving en na de hele doorschuif-lus, met
    de eindtoestand. De idempotency-key hangt aan (schedule, nieuwe datum): een
    herhaalde cron-beurt op dezelfde uitkomst geeft dus geen tweede mail, een
    latere verschuiving naar een andere datum wel een verse.

    Een klant zonder e-mailadres krijgt geen mail en geen fout: `enqueue` gooit
    op een lege ontvanger, dus dat vangen we hier af. De verschuiving zelf is
    dan al gebeurd en blijft staan.
    """
    recipient = schedule.customer.email if schedule.customer else ""
    if not recipient:
        logger.info(
            "recurring_schedule_closure_shift_no_customer_email",
            extra={"tenant": schedule.tenant.slug, "schedule_id": schedule.id},
        )
        return

    from notifications.services.communication_context import context_voor_queue

    sleutel = f"recurring-closure-shift:{schedule.id}:{new_date.isoformat()}"
    enqueue(
        tenant_id=schedule.tenant_id,
        mail_type="recurring_closure_shifted",
        recipient=recipient,
        context_ids={
            "schedule_id": schedule.id,
            "closed_date": closed_date.isoformat(),
            "new_date": new_date.isoformat(),
            **({"vervallen": [d.isoformat() for d in vervallen]} if vervallen else {}),
        },
        idempotency_key=sleutel,
        # Taal van de vaste bestelling (COMMIT_78C003).
        communication_context=context_voor_queue(
            tenant=schedule.tenant, event_key=sleutel, recipient=recipient, schedule=schedule
        ),
    )


def _first_open_run_date(schedule: OrderSchedule, location: PickupLocation | None) -> date | None:
    """Eerste fulfilment-datum vanaf `next_run_date` die open is EN niet voorbij is.

    `location=None` betekent hier bezorgen: dan tellen alleen de tenantbrede
    sluitingen mee, dezelfde regel als in `announcements.services`.

    Retourneert `next_run_date` zelf als die al aan beide voldoet, en None als de
    doorschuif-lus er niet komt (dat is het alarm, geen stilte). Een dag die de
    klant oversloeg telt niet als nieuwe dag (koude blik Fase B, bevinding 3).

    Twee ondergrenzen, allebei nodig:

    - het einde van de sluiting die de datum raakt;
    - gisteren, want de cron haalt schedules op met alleen een BOVENgrens
      (`next_run_date__lte=threshold`). Een afspraak die al maanden vaststaat op
      een gesloten dag komt hier dus binnen met een datum ver in het verleden, en
      het einde van die oude sluiting ligt dan ook in het verleden. Zonder deze
      grens schuift zo'n vastzitter door naar een datum die al voorbij is, en gaat
      die datum als "je nieuwe afhaaldag" de klantmail in.

    De verste van de twee wint, dus één sprong lost allebei tegelijk op.
    """
    from recurring_orders.services.overgeslagen import overgeslagen_dagen

    floor = timezone.localdate() - timedelta(days=1)
    overgeslagen = overgeslagen_dagen(schedule)
    run_date = schedule.next_run_date
    for _ in range(MAX_CLOSURE_HOPS):
        period_end = blocking_period_end_for(schedule.tenant, location, run_date)
        if period_end is None and run_date > floor and run_date not in overgeslagen:
            return run_date
        # Een open maar overgeslagen dag is geen nieuwe afhaaldag: één stap verder.
        boundary = max(period_end, floor) if period_end is not None else max(run_date, floor)
        try:
            run_date = first_run_after(
                frequency=schedule.frequency,
                weekday_mask=schedule.weekday_mask,
                interval_days=schedule.interval_days,
                from_date=run_date,
                until_date=boundary,
            )
        except ValueError:
            logger.exception(
                "recurring_schedule_closure_shift_failed",
                extra={
                    "tenant": schedule.tenant.slug,
                    "schedule_id": schedule.id,
                    "run_date": run_date.isoformat(),
                    "boundary": boundary.isoformat(),
                },
            )
            return None

    logger.error(
        "recurring_schedule_closure_shift_hop_limit",
        extra={
            "tenant": schedule.tenant.slug,
            "schedule_id": schedule.id,
            "run_date": run_date.isoformat(),
            "max_hops": MAX_CLOSURE_HOPS,
        },
    )
    return None

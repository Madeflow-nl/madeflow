"""Sluiting ruimt klaarstaande herhaal-bestellingen op.

Een herhaling maakt zeven dagen vooruit al een bestelling aan. Zet de bakker
daarna een sluiting over die dag, dan bleef die bestelling gewoon staan: brood
dat niemand bakt, en bij automatische incasso zelfs een bedrag dat afgeschreven
zou worden voor een dag dat de winkel dicht was. Deze service annuleert die
bestellingen.

Bewust ongeacht de cutoff: bij pauzeren geldt "alleen wat nog te wijzigen is",
maar hier is de bakkerij dicht en valt er niets te bakken. Alleen herhaal-orders
(via ``ScheduleOrderLink``); gewone webshop-orders blijven staan, dat is een
eigen beslissing van de bakker.

Zie ``docs/features/herhaling-incasso.md`` en ``docs/features/sluitingen-en-meldingen.md``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from functools import partial
from typing import TYPE_CHECKING

from django.contrib.auth.base_user import AbstractBaseUser
from django.contrib.auth.models import AnonymousUser, User
from django.utils import timezone

from core.logging import get_logger
from recurring_orders.models import ScheduleOrderLink

if TYPE_CHECKING:
    from core.models import Tenant

logger = get_logger(__name__)

#: Statussen waar niets meer aan te annuleren valt.
TERMINAL_ORDER_STATUSES = frozenset({"cancelled", "completed", "refunded", "failed"})

CANCEL_REASON = "Bakkerij gesloten"


@dataclass
class CancelledSchedule:
    """Wat er bij één herhaling is geannuleerd."""

    schedule_id: int
    customer_name: str
    dates: list[date] = field(default_factory=list)
    next_run_date: date | None = None


@dataclass
class CancelSummary:
    """Het resultaat van een opruimronde, klaar voor de meldingen (COMMIT_10)."""

    per_schedule: list[CancelledSchedule] = field(default_factory=list)
    #: Bestellingen die niet geannuleerd konden worden (bijvoorbeeld een
    #: gelockte productiebatch). De ronde loopt door; de bakker ziet ze in de
    #: melding.
    failed: int = 0

    @property
    def order_count(self) -> int:
        return sum(len(item.dates) for item in self.per_schedule)


def cancel_recurring_orders_in_closure(
    tenant: Tenant,
    *,
    actor: AbstractBaseUser | AnonymousUser | None = None,
) -> CancelSummary:
    """Annuleer klaarstaande herhaal-bestellingen die in een sluiting vallen.

    Waarheids-contract:
    - Kijkt naar alle actieve blokkerende mededelingen van deze bakkerij, dus de
      functie is los aanroepbaar en idempotent: een tweede ronde vindt niets
      meer, want de bestellingen staan dan op ``cancelled``.
    - Een bestelling telt mee als haar fulfilment-datum in een sluiting valt die
      voor haar afhaalpunt geldt (lege locatielijst = alle locaties, dezelfde
      regel als ``announcements.services.blocked_dates_for``). Bij een bezorging
      is dat de bezorgdatum, en tellen alleen de tenantbrede sluitingen.
    - Een bestelling met een leverdag vóór vandaag wordt nooit aangeraakt.
    - Terminale bestellingen (afgehaald, geannuleerd, terugbetaald, mislukt)
      worden nooit aangeraakt.
    - Ongeacht de cutoff: de bakkerij is dicht, er valt niets te bakken.
    - Alleen herhaal-bestellingen; gewone webshop-orders blijven staan.
    - Er gaat hier geen klantmail uit; de samenvatting voedt de meldingen
      (COMMIT_10).
    """
    from announcements.services import blocking_period_end_for
    from core.services.activity_log import log_activity
    from orders.services.order_cancel import OrderCancelService
    from recurring_orders.services.levering import _vanaf_vandaag

    cancel_svc = OrderCancelService()
    summary = CancelSummary()

    # Ondergrens op vandaag: een sluiting kan alleen bestellingen opruimen die
    # nog moeten komen. Zonder die grens liep elke opslag van een mededeling en
    # elke cron-ronde álle ScheduleOrderLink-rijen ooit af, met per rij een
    # sluiting-query erachteraan. De echte leverdag telt, niet de ritmedag: een
    # verzette bestelling kan een ritmedag in het verleden hebben en nog moeten
    # komen, of al opgehaald zijn terwijl haar ritmedag nog komt (3 dec 2026).
    vandaag = timezone.localdate()
    links = (
        ScheduleOrderLink.objects.filter(_vanaf_vandaag(), schedule__tenant=tenant)
        .exclude(order__status__in=TERMINAL_ORDER_STATUSES)
        .select_related("order", "schedule", "schedule__customer", "order__pickup_location")
        .order_by("schedule_id", "run_date")
    )

    per_schedule: dict[int, CancelledSchedule] = {}
    for link in links:
        order = link.order
        # Afhaaldatum bij afhalen, bezorgdatum bij bezorgen. Een bezorgorder
        # heeft geen `pickup_date` en geen afhaalpunt; `location=None` betekent
        # voor `blocking_period_end_for` "alleen tenantbrede sluitingen tellen",
        # en dat is precies de regel voor een bezorging.
        fulfilment_date = order.fulfilment_date or link.run_date
        if fulfilment_date < vandaag:
            continue
        if blocking_period_end_for(tenant, order.pickup_location, fulfilment_date) is None:
            continue

        # OrderCancelService verwacht een concrete User (of None); een anonieme
        # bezoeker komt hier niet, maar de typering van de views laat hem toe.
        cancel_actor = actor if isinstance(actor, User) else None
        try:
            cancel_svc.cancel(
                order,
                actor=cancel_actor,
                reason=CANCEL_REASON,
                notify_customer=False,
            )
            log_activity(
                tenant=tenant,
                actor=actor,
                action="recurring_order_cancelled_by_closure",
                target_type="order",
                target_id=order.pk,
                target_label=order.order_number or "",
            )
        except Exception:  # noqa: BLE001 - één bestelling mag de ronde niet stoppen
            # Bijvoorbeeld een order in een gelockte productiebatch: die weigert
            # de statusovergang. Zonder deze vangst bleven de al geannuleerde
            # klanten zonder mail zitten (notify draait pas na de lus) en
            # struikelde elke volgende ronde op dezelfde bestelling.
            logger.exception(
                "recurring_order_closure_cancel_failed",
                extra={"tenant": tenant.slug, "order_id": order.pk},
            )
            summary.failed += 1
            continue
        item = per_schedule.setdefault(
            link.schedule_id,
            CancelledSchedule(
                schedule_id=link.schedule_id,
                customer_name=link.schedule.customer.name if link.schedule.customer else "",
                next_run_date=link.schedule.next_run_date,
            ),
        )
        item.dates.append(fulfilment_date)

    summary.per_schedule = list(per_schedule.values())
    if summary.order_count:
        logger.info(
            "recurring_orders_cancelled_by_closure",
            extra={"tenant": tenant.slug, "orders": summary.order_count},
        )
    return summary


def notify_closure_cancellations(tenant: Tenant, summary: CancelSummary) -> None:
    """Mail de klanten en meld de bakker wat er is vervallen.

    Waarheids-contract:
    - Per geannuleerde afhaaldag precies één klantmail (idempotency-key op
      herhaling plus datum), dus een tweede cron-beurt mailt niemand opnieuw.
    - De sluitingstekst van de bakker komt pas in de renderer, en alleen als het
      bericht ook voor klantogen bedoeld is. In de queue-args staan alleen ids en
      datums.
    - De bakker krijgt één gebundelde melding per opruimronde, met het aantal.
    - Zonder e-mailadres gaat er geen mail; dat is geen fout.
    """
    # audit: geen gebruikersactie - meldingen bij de opruimronde; de annuleringen
    # zelf staan al als recurring_order_cancelled_by_closure in de audit trail.
    from alerts.services import AlertService

    if not summary.order_count and not summary.failed:
        return

    for item in summary.per_schedule:
        _mail_customer_for_schedule(tenant, item)

    bericht = (
        "De klanten zijn op de hoogte gebracht. Voor deze dagen wordt niets in rekening gebracht."
    )
    if summary.failed:
        bericht += (
            f" Let op: {summary.failed} bestelling(en) konden niet geannuleerd worden, "
            "bijvoorbeeld omdat ze in een gelockte productiebatch zitten. Loop die zelf na."
        )
    AlertService.create(
        tenant=tenant,
        alert_type="recurring_closure_cancelled",
        title=f"{summary.order_count} vaste bestellingen vervallen door de sluiting",
        message=bericht,
        link="/herhalingen/",
    )


def _mail_customer_for_schedule(tenant: Tenant, item: CancelledSchedule) -> None:
    """Eén mail per vervallen afhaaldag van deze herhaling."""
    from django.db import transaction

    from notifications.email_queue.enqueue import enqueue
    from recurring_orders.models import OrderSchedule

    schedule = (
        OrderSchedule.objects.filter(pk=item.schedule_id, tenant=tenant)
        .select_related("customer")
        .first()
    )
    if schedule is None:
        return
    email = (schedule.customer.email or "").strip() if schedule.customer else ""
    if not email:
        logger.info("closure_cancel_mail_skipped_no_email", schedule_id=item.schedule_id)
        return

    tenant_id = tenant.pk
    schedule_id = item.schedule_id
    next_date = item.next_run_date.isoformat() if item.next_run_date else ""

    def _queue(stamp: str) -> None:
        """Eigen functie en geen lambda in de lus: anders zou elke callback de
        laatste datum pakken."""
        from notifications.services.communication_context import context_voor_queue

        sleutel = f"recurring-closure-cancel:{schedule_id}:{stamp}"
        enqueue(
            tenant_id=tenant_id,
            mail_type="recurring_order_cancelled_by_closure",
            recipient=email,
            context_ids={
                "schedule_id": schedule_id,
                "cancelled_date": stamp,
                "next_date": next_date,
            },
            idempotency_key=sleutel,
            # Taal van de vaste bestelling (COMMIT_78C003).
            communication_context=context_voor_queue(
                tenant=tenant, event_key=sleutel, recipient=email, schedule=schedule
            ),
        )

    for cancelled in item.dates:
        stamp = cancelled.isoformat()
        transaction.on_commit(partial(_queue, stamp))


def after_closure_saved(
    tenant: Tenant,
    actor: AbstractBaseUser | AnonymousUser | None = None,
) -> CancelSummary | None:
    """Ruim op na het opslaan of aanzetten van een sluiting.

    Fail-open naar de bakker toe: gaat het opruimen mis, dan blijft de mededeling
    gewoon opgeslagen en komt de fout in de logs. Een mededeling die niet
    opgeslagen kan worden omdat het opruimen struikelt, is erger dan een
    opruimronde die de cron een dag later alsnog doet.
    """
    try:
        summary = cancel_recurring_orders_in_closure(tenant, actor=actor)
        notify_closure_cancellations(tenant, summary)
        return summary
    except Exception:  # noqa: BLE001 - opslaan van de mededeling mag nooit falen
        logger.exception("closure_cancel_failed", extra={"tenant": tenant.slug})
        return None

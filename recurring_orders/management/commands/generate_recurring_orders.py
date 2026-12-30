"""Cron-command: genereer automatisch herhaalde orders voor due schedules.

Draait elk uur op :04 (zie core/planning.py). Loopt alle non-demo tenants af.
Per due schedule:

1. Sluiting-check: valt `next_run_date` (pickup-dag) op een gesloten dag voor de
   pickup-locatie van dat schedule (`announcements.services.blocked_dates_for`),
   dan deze order overslaan en de afspraak doorschuiven naar de eerste afhaal na
   de sluiting (`recurring_orders.services.closure_shift.shift_past_closure`).
   De datum laten staan is geen optie: die dag wordt nooit vanzelf open, dus de
   afspraak zou eeuwig in de skip-tak blijven hangen.
2. Anders: `generate_due_order(schedule)`.

Alle overgeslagen schedules van een tenant worden gebundeld in EEN notificatie
naar tenant.notification_email, met per klant de nieuwe afhaaldatum. Die mail
gaat pas na de hele lus, zodat hij de eindtoestand draagt; de idempotency-key
hangt aan de nieuwe datums, zodat een volgende sluiting weer een verse melding
geeft en dezelfde sluiting niet herhaald wordt.

NL-feestdagen worden NIET automatisch overgeslagen: de bakker bepaalt zelf via
openingsdagen en blokkerende mededelingen (sluitingen) wanneer er geen orders
gegenereerd worden.

Voor v1 ondersteunt `generate_due_order` alleen `pickup` fulfilment. Delivery
en counter worden in de service overgeslagen met log-event.

next_run_date semantiek: pickup-dag van de klant. Cron tikt
`production_lead_days` van tevoren zodat de order op tijd in productie kan.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from django.core.management.base import BaseCommand, CommandParser
from django.db.models import F, Q
from django.utils import timezone

from announcements.services import blocked_dates_for
from core.logging import get_logger
from core.models import Tenant
from notifications.email_queue.enqueue import enqueue
from recurring_orders.models import OrderSchedule
from recurring_orders.services import generate_due_order
from recurring_orders.services.closure_shift import shift_past_closure

if TYPE_CHECKING:
    from orders.models import PickupLocation

logger = get_logger(__name__)

# (schedule, oude afhaaldatum, reden van de sluiting, nieuwe afhaaldatum of None)
ClosureSkip = tuple["OrderSchedule", date, str, "date | None"]


@dataclass
class GenerationStats:
    """Resultaat-telling per tenant voor logging en summary."""

    created: int = 0
    skipped: int = 0
    errors: int = 0
    closure_skipped: int = 0
    closure_shifted: int = 0
    schedule_ids: list[int] = field(default_factory=list)


class Command(BaseCommand):
    help = (
        "Genereer automatisch herhaalde orders voor due schedules. Draait elk uur via de planning."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Log wat er zou gebeuren zonder orders aan te maken.",
        )
        parser.add_argument(
            "--tenant",
            type=str,
            help="Alleen voor specifieke tenant (slug).",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        dry_run: bool = options["dry_run"]
        tenant_slug: str | None = options.get("tenant")

        if tenant_slug:
            tenants = Tenant.objects.filter(slug=tenant_slug)
            if not tenants.exists():
                self.stderr.write(f"Tenant met slug '{tenant_slug}' niet gevonden.")
                return
        else:
            from core.utils import get_non_demo_tenants

            tenants = get_non_demo_tenants()

        for tenant in tenants:
            stats = _process_tenant(tenant, dry_run, self)
            summary = (
                f"GENERATE_RECURRING_ORDERS: tenant={tenant.slug} "
                f"created={stats.created} skipped={stats.skipped} "
                f"closure_skipped={stats.closure_skipped} "
                f"closure_shifted={stats.closure_shifted} "
                f"errors={stats.errors} dry_run={dry_run}"
            )
            self.stdout.write(summary)
            logger.info(summary)


def _process_tenant(
    tenant: Tenant,
    dry_run: bool,
    cmd: BaseCommand,
) -> GenerationStats:
    """Verwerk alle due schedules voor een tenant."""
    stats = GenerationStats()
    today = timezone.localdate()

    # Vangnet: een sluiting die via een ander pad ontstond (import, shell, of een
    # opruimronde die eerder struikelde) laat klaarstaande herhaal-bestellingen
    # staan. Idempotent, dus dubbel aanroepen is onschadelijk.
    if not dry_run:
        from recurring_orders.services.closure_cancel import after_closure_saved

        after_closure_saved(tenant)

    # next_run_date semantiek = pickup-dag. Filter zodat orders X dagen voor
    # pickup verschijnen (tenant.recurring_order_advance_days, default 7).
    # Geeft klant en bakker tijd om te wijzigen voor de cutoff.
    threshold = today + timedelta(days=tenant.recurring_order_advance_days)

    due_schedules = list(
        OrderSchedule.objects.for_tenant(tenant)
        .filter(is_active=True, next_run_date__lte=threshold)
        # Pauze-gate op afhaaldatum: een gepauzeerde schedule schuift zijn
        # next_run_date door tot ná paused_until (COMMIT_5), dus zodra
        # paused_until <= next_run_date is de pauze "verlopen" en mag de eerste
        # afhaal ná de pauze zijn 7 dagen productietijd krijgen. Today-gebaseerd
        # zou die eerste order pas op de dag zelf genereren (zonder lead-time).
        .filter(Q(paused_until__isnull=True) | Q(paused_until__lte=F("next_run_date")))
        .select_related(
            "customer",
            "template_order",
            "template_order__pickup_location",
            "template",
            "template__pickup_location",
        )
    )
    if not due_schedules:
        return stats

    # Gesloten dagen per locatie (gedeelde bron blocked_dates_for): 1 query per
    # unieke locatie i.p.v. per schedule. Venster = de range van due run-datums.
    run_dates = [s.next_run_date for s in due_schedules]
    window_start, window_end = min(run_dates), max(run_dates)
    blocked_by_location: dict[int | None, dict[date, str]] = {}

    def _blocked_for(location: PickupLocation | None) -> dict[date, str]:
        key = location.id if location else None
        if key not in blocked_by_location:
            blocked_by_location[key] = blocked_dates_for(
                tenant, location, start=window_start, end=window_end
            )
        return blocked_by_location[key]

    # (schedule, oude run_date, reden, nieuwe run_date) van overgeslagen
    # schedules, voor de gebundelde mail. De nieuwe datum is None als het
    # doorschuiven niet lukte; de mail meldt dat dan als "nog niet verzet".
    closure_skips: list[ClosureSkip] = []

    from recurring_orders.services.order_link import dag_is_gedekt
    from recurring_orders.services.overgeslagen import overgeslagen_dagen, zet_overgeslagen

    zet_overgeslagen(due_schedules, tenant)  # één query voor alle afspraken
    for schedule in due_schedules:
        run_date = schedule.next_run_date
        location = schedule.template.pickup_location if schedule.template else None
        blocked = _blocked_for(location)
        try:
            # Een dag die de klant zelf oversloeg is geen verschuiving: de generator
            # passeert hem stil (koude blik Fase B, bevinding 3). Net zo een dichte dag
            # die de klant al naar een andere dag verzette (PLAN_LEVERING_ANDERE_DAG): die
            # levering bestaat, dus geen sluitingsmail; `generate_due_order` schuift door.
            if (
                run_date in blocked
                and run_date not in overgeslagen_dagen(schedule)
                and not dag_is_gedekt(schedule, run_date)
            ):
                _skip_for_closure(
                    schedule,
                    run_date,
                    blocked[run_date],
                    dry_run=dry_run,
                    stats=stats,
                    closure_skips=closure_skips,
                )
                continue

            if location is not None and not location.is_within_period(run_date):
                # Vangnet: de voordeur weigert vaste bestellingen op tijdelijke
                # locaties. Komt het toch voor, dan geen order op een dag
                # waarop de locatie niet bestaat; luid loggen zodat het opvalt.
                stats.skipped += 1
                logger.error(
                    "generate_recurring_orders_outside_location_period",
                    extra={
                        "tenant": tenant.slug,
                        "schedule_id": schedule.id,
                        "run_date": run_date.isoformat(),
                    },
                )
                continue

            if dry_run:
                cmd.stdout.write(
                    f"[DRY-RUN] zou order maken voor schedule {schedule.id} "
                    f"(klant={schedule.customer}, run_date={run_date})"
                )
                stats.skipped += 1
                continue

            order = generate_due_order(schedule)
            if order is None:
                stats.skipped += 1
            else:
                stats.created += 1
                stats.schedule_ids.append(schedule.id)
        except Exception:
            stats.errors += 1
            logger.exception(
                "generate_recurring_orders_schedule_error",
                extra={"tenant": tenant.slug, "schedule_id": schedule.id},
            )

    if not dry_run and closure_skips and tenant.notification_email:
        _notify_tenant_closure_skip(tenant, closure_skips)

    return stats


def _skip_for_closure(
    schedule: OrderSchedule,
    run_date: date,
    reason: str,
    *,
    dry_run: bool,
    stats: GenerationStats,
    closure_skips: list[ClosureSkip],
) -> None:
    """Sla deze run over en schuif de afspraak door tot na de sluiting.

    De datum laten staan is geen optie: die dag wordt nooit vanzelf open, dus de
    afspraak zou eeuwig in deze tak blijven hangen. Het doorschuiven zelf leeft
    in `shift_past_closure`; hier alleen aanroepen, tellen en loggen. Een
    droogloop schrijft niets: dan blijft het bij de telling.

    De `finally` is er zodat een schedule dat NIET verzet kon worden toch in de
    bakkersmail belandt, als "nog niet verzet". Zonder die volgorde valt precies
    de vastzitter waar je van moet weten stil uit de melding. De fout zelf loopt
    door naar de per-schedule vangnet in `_process_tenant`, die hem als error
    telt; de rest van de tenant loopt gewoon verder.
    """
    stats.closure_skipped += 1
    new_date: date | None = None
    try:
        if not dry_run:
            new_date = shift_past_closure(schedule)
    finally:
        if new_date is not None:
            stats.closure_shifted += 1
        closure_skips.append((schedule, run_date, reason, new_date))
        logger.info(
            "generate_recurring_orders_closure_skip",
            extra={
                "tenant": schedule.tenant.slug,
                "schedule_id": schedule.id,
                "run_date": run_date.isoformat(),
                "new_run_date": new_date.isoformat() if new_date else None,
            },
        )


def _notify_tenant_closure_skip(tenant: Tenant, skips: list[ClosureSkip]) -> None:
    """Stuur EEN gebundelde notificatie over herhaalorders overgeslagen op sluitingen.

    Wordt pas na de hele schedule-lus aangeroepen, zodat de mail de eindtoestand
    draagt: per klant de nieuwe afhaaldatum, niet alleen "overgeslagen".

    Idempotency-key op de gesorteerde set NIEUWE datums (met de oude datum als
    terugval voor een skip die niet verzet kon worden). Aan de oude datums hangen
    zou betekenen dat een tweede sluiting op dezelfde dag geen verse melding
    geeft; aan de cron-beurt hangen zou een mail-kraan geven bij een run per
    kwartier. Alleen schedule-id + datums + reden in context_ids; de renderer
    resolveert de klantnaam zelf, zodat er geen klantdata in de task-args
    belandt.
    """
    from notifications.services.communication_context import context_voor_queue

    key_dates = sorted({(new or old).isoformat() for _, old, _, new in skips})
    sleutel = f"closure-skip:{tenant.id}:{','.join(key_dates)}"
    enqueue(
        tenant_id=tenant.id,
        mail_type="tenant_vacation_skip_notice",
        recipient=tenant.notification_email,
        context_ids={
            "skips": [
                {
                    "schedule_id": s.id,
                    "date": old.isoformat(),
                    "reason": reason,
                    "new_date": new.isoformat() if new else None,
                }
                for s, old, reason, new in skips
            ]
        },
        idempotency_key=sleutel,
        # Gedeelde mailbox van de bakkerij: tenantstandaard (COMMIT_78C004).
        communication_context=context_voor_queue(
            tenant=tenant, event_key=sleutel, recipient=tenant.notification_email
        ),
    )

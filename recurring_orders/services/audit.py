"""Audit-hook services voor recurring schedules.

Per-domein helpers die naar de generieke `core.AuditLog`-tabel schrijven.
`target` op de AuditLog wijst via GFK naar `ScheduleTemplate` (of straks
`OrderSchedule` voor next-run/frequency/locatie wijzigingen in COMMIT_21-23).

Geen IP/user-agent (privacy-besluit, zie PLAN_ORDER_WIJZIGING beslissing 10).
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any

from django.contrib.contenttypes.models import ContentType

from core.models.audit_log import ActorType, AuditLog

if TYPE_CHECKING:
    from django.contrib.auth.models import User

    from recurring_orders.models import OrderSchedule, ScheduleTemplate


def log_template_lines_changed(
    template: ScheduleTemplate,
    old_lines: list[dict[str, Any]],
    new_lines: list[dict[str, Any]],
    actor_user: User | None = None,
    actor_type: str = ActorType.SYSTEM,
) -> AuditLog:
    """Schrijf één AuditLog-entry voor een ScheduleTemplate-target.

    `old_lines` en `new_lines` zijn lijsten van dicts met minimaal
    `product_id` en `quantity` (volgorde op `id`), plus `option_ids` en
    `custom_text` (`template_regels.regels_snapshot`). De delta wordt opgeslagen
    als-is in `field_changes`; reconstructie van de exacte diff is aan de
    consumer (audit-viewer) - lijst is klein genoeg (~10-20 regels) om
    integraal te bewaren.
    """
    ct = ContentType.objects.get_for_model(template.__class__)
    return AuditLog.objects.create(
        tenant_id=template.tenant_id,
        target_content_type=ct,
        target_id=template.pk,
        actor_user=actor_user,
        actor_type=actor_type,
        action="template_lines_changed",
        field_changes={"lines": {"old": old_lines, "new": new_lines}},
    )


def log_next_run_date_changed(
    schedule: OrderSchedule,
    old_date: date,
    new_date: date,
    actor_user: User | None = None,
    actor_type: str = ActorType.SYSTEM,
    requested_date: date | None = None,
) -> AuditLog:
    """Schrijf AuditLog voor een wijziging op `OrderSchedule.next_run_date`.

    Target = OrderSchedule (niet ScheduleTemplate). Eerstvolgende cron-run leest
    de nieuwe datum, daarna schuift hij weer regulier op via calculate_next_run_date.

    `requested_date` is de dag die de klant aanwees, als die afwijkt van waar de
    afspraak uitkwam. Dat gebeurt wanneer de afhaal van die periode al klaarstond
    en meeverhuisde: de afspraak wijst dan naar de periode erna. Zonder dit veld
    leest een latere diagnose de doorgeschoven datum als de keuze van de klant.
    """
    field_changes: dict[str, object] = {
        "next_run_date": {"old": old_date.isoformat(), "new": new_date.isoformat()}
    }
    if requested_date is not None and requested_date != new_date:
        field_changes["requested_date"] = requested_date.isoformat()
    ct = ContentType.objects.get_for_model(schedule.__class__)
    return AuditLog.objects.create(
        tenant_id=schedule.tenant_id,
        target_content_type=ct,
        target_id=schedule.pk,
        actor_user=actor_user,
        actor_type=actor_type,
        action="next_run_date_changed",
        field_changes=field_changes,
    )


def log_template_location_changed(
    template: ScheduleTemplate,
    old_location_id: int,
    new_location_id: int,
    actor_user: User | None = None,
    actor_type: str = ActorType.SYSTEM,
) -> AuditLog:
    """Schrijf AuditLog voor een wijziging op `ScheduleTemplate.pickup_location`."""
    ct = ContentType.objects.get_for_model(template.__class__)
    return AuditLog.objects.create(
        tenant_id=template.tenant_id,
        target_content_type=ct,
        target_id=template.pk,
        actor_user=actor_user,
        actor_type=actor_type,
        action="template_location_changed",
        field_changes={"pickup_location_id": {"old": old_location_id, "new": new_location_id}},
    )


def log_schedule_paused(
    schedule: OrderSchedule,
    old_until: date | None,
    new_until: date,
    skip_kind: str,
    actor_user: User | None = None,
    actor_type: str = ActorType.SYSTEM,
) -> AuditLog:
    """Schrijf AuditLog voor pause/skip-actie op een schedule (COMMIT_23).

    `skip_kind` is 'single_skip' (klant slaat 1 run over) of 'window_pause'
    (klant pauzeert tot een gekozen datum). Beide gebruiken hetzelfde
    `paused_until`-veld; de kind helpt in audit-history bij analyse.
    """
    ct = ContentType.objects.get_for_model(schedule.__class__)
    return AuditLog.objects.create(
        tenant_id=schedule.tenant_id,
        target_content_type=ct,
        target_id=schedule.pk,
        actor_user=actor_user,
        actor_type=actor_type,
        action="schedule_paused",
        field_changes={
            "paused_until": {
                "old": old_until.isoformat() if old_until else None,
                "new": new_until.isoformat(),
            },
            "kind": skip_kind,
        },
    )


def log_frequency_changed(
    schedule: OrderSchedule,
    old_frequency: str,
    new_frequency: str,
    old_weekday_mask: list[int],
    new_weekday_mask: list[int],
    old_interval_days: int | None,
    new_interval_days: int | None,
    old_next_run_date: date,
    new_next_run_date: date,
    actor_user: User | None = None,
    actor_type: str = ActorType.SYSTEM,
) -> AuditLog:
    """Schrijf AuditLog voor wijziging op `OrderSchedule.frequency` (COMMIT_22).

    Bevat de complete delta voor frequency-tuple plus de bijbehorende
    recomputed `next_run_date` (komt uit `schedule_helpers.calculate_next_run_date`).
    """
    ct = ContentType.objects.get_for_model(schedule.__class__)
    return AuditLog.objects.create(
        tenant_id=schedule.tenant_id,
        target_content_type=ct,
        target_id=schedule.pk,
        actor_user=actor_user,
        actor_type=actor_type,
        action="frequency_changed",
        field_changes={
            "frequency": {"old": old_frequency, "new": new_frequency},
            "weekday_mask": {"old": old_weekday_mask, "new": new_weekday_mask},
            "interval_days": {"old": old_interval_days, "new": new_interval_days},
            "next_run_date": {
                "old": old_next_run_date.isoformat(),
                "new": new_next_run_date.isoformat(),
            },
        },
    )

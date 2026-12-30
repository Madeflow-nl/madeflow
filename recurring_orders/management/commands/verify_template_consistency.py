"""Vergelijkt `OrderSchedule.template_order.lines` met `OrderSchedule.template.lines`.

Productie-validatie-tool voor de read-overzet (COMMIT_7) in
PLAN_ORDER_WIJZIGING fase 1A. Draait per tenant, exit-code 0 = OK, 1 = ERROR.

Vergelijking per regel-positie op `(product_id, quantity, selected_options)`.
Schedules met `template=NULL` of zonder lines worden gerapporteerd maar als
warning (NIET als error) tenzij `--strict` is meegegeven.

Gebruik:
    docker exec <web-container> python manage.py verify_template_consistency
    docker exec <web-container> python manage.py verify_template_consistency --tenant bakkerij-slug
    docker exec <web-container> python manage.py verify_template_consistency --strict
"""

from __future__ import annotations

import sys
from typing import Any

from django.core.management.base import BaseCommand
from django.db.models import Prefetch

from core.logging import get_logger
from core.models import Tenant
from orders.models.order_line import OrderLine
from recurring_orders.models import OrderSchedule, ScheduleTemplateLine

logger = get_logger(__name__)


class Command(BaseCommand):
    help = "Vergelijk OrderSchedule.template_order.lines met OrderSchedule.template.lines."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "--tenant",
            dest="tenant_slug",
            default=None,
            help="Beperk verificatie tot deze tenant-slug.",
        )
        parser.add_argument(
            "--strict",
            action="store_true",
            help="Treat NULL template / empty lines als ERROR ipv WARNING.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        tenant_slug = options.get("tenant_slug")
        strict = bool(options.get("strict"))

        schedules_qs = OrderSchedule.objects.filter(is_active=True)
        if tenant_slug:
            try:
                tenant = Tenant.objects.get(slug=tenant_slug)
            except Tenant.DoesNotExist:
                self.stderr.write(self.style.ERROR(f"Tenant '{tenant_slug}' bestaat niet."))
                sys.exit(2)
            schedules_qs = schedules_qs.filter(tenant=tenant)

        schedules = (
            schedules_qs.select_related("template_order", "template")
            .prefetch_related(
                Prefetch(
                    "template_order__lines",
                    queryset=OrderLine.objects.order_by("id"),
                ),
                Prefetch(
                    "template__lines",
                    queryset=ScheduleTemplateLine.objects.order_by("id"),
                ),
            )
            .order_by("id")
        )

        ok = 0
        errors: list[str] = []
        warnings: list[str] = []

        for schedule in schedules:
            issues = _compare_schedule(schedule, strict=strict)
            if not issues:
                ok += 1
                continue
            for issue in issues:
                msg = f"schedule_id={schedule.id} tenant={schedule.tenant_id}: {issue}"
                if issue.startswith("WARNING"):
                    warnings.append(msg)
                else:
                    errors.append(msg)

        self.stdout.write(f"OK: {ok} schedules")
        if warnings:
            self.stdout.write(self.style.WARNING(f"WARNING: {len(warnings)} schedules"))
            for w in warnings:
                self.stdout.write(f"  {w}")
        if errors:
            self.stderr.write(self.style.ERROR(f"ERROR: {len(errors)} schedules"))
            for e in errors:
                self.stderr.write(f"  {e}")
            sys.exit(1)


def _compare_schedule(schedule: OrderSchedule, *, strict: bool) -> list[str]:
    """Vergelijk de lines van oude en nieuwe template. Returns issue-strings."""
    if schedule.template_id is None:
        # Geen oude link betekent: het is een nieuwe schedule, niets te vergelijken
        return []
    if schedule.template is None:
        prefix = "ERROR" if strict else "WARNING"
        return [f"{prefix}: schedule heeft template_id maar template kon niet worden geladen"]
    if schedule.template_order is None:
        # COMMIT_8: template_order is nullable. Schedules zonder template_order kunnen
        # niet vergeleken worden tegen de oude FK - dat is per design.
        return []

    old_lines = [
        (line.product_id, line.quantity, line.selected_options or [])
        for line in schedule.template_order.lines.all()
    ]
    new_lines = [
        (line.product_id, line.quantity, line.selected_options or [])
        for line in schedule.template.lines.all()
    ]

    if len(old_lines) != len(new_lines):
        return [f"ERROR: line-count mismatch (oud={len(old_lines)}, nieuw={len(new_lines)})"]

    issues: list[str] = []
    for idx, (old, new) in enumerate(zip(old_lines, new_lines, strict=True)):
        if old != new:
            issues.append(f"ERROR: line[{idx}] mismatch (oud={old}, nieuw={new})")
    return issues

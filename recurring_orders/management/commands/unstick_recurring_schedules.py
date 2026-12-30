"""Herstel-commando: herhaalafspraken die in het verleden zijn blijven hangen.

Handwerk, geen cron. De cron zelf schuift sinds de closure-shift-fix vanzelf
door, maar afspraken die vóór die fix vast kwamen te zitten staan er nog. Dit
commando vindt ze en zet ze recht via `update_next_run_date`, dus MET open-dag-,
capaciteits- en audit-controle. Dat is precies andersom dan het cron-pad, waar
die validatie de deadlock in een nieuwe vorm zou terugbrengen: hier staat een
mens aan de knop en is een geweigerde datum juist informatie.

Droogloop is de DEFAULT. Zonder `--apply` wordt er niets geschreven, ook niet
zonder `--tenant`. `--dry-run` is de expliciete vorm van diezelfde droogloop, zodat
de aanroep in het runbook leesbaar blijft.

Usage:
    python manage.py unstick_recurring_schedules
    python manage.py unstick_recurring_schedules --tenant=mijn-bakkerij
    python manage.py unstick_recurring_schedules --tenant=mijn-bakkerij --apply
"""

from __future__ import annotations

from datetime import date
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.utils import timezone

from core.models import Tenant
from recurring_orders.models import OrderSchedule
from recurring_orders.schedule_helpers import first_run_after
from recurring_orders.services.template_edit import update_next_run_date


class Command(BaseCommand):
    help = (
        "Vind herhaalafspraken met een afhaaldatum in het verleden en zet ze recht. "
        "Toont standaard alleen; schrijven vereist --apply."
    )

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--tenant",
            type=str,
            help="Beperk tot een tenant (slug). Zonder deze vlag: alle tenants.",
        )
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Schrijf de nieuwe datums weg. Zonder deze vlag gebeurt er niets.",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Expliciete droogloop (dit is ook het gedrag zonder --apply).",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        apply_changes: bool = options["apply"]
        if apply_changes and options["dry_run"]:
            raise CommandError("--apply en --dry-run sluiten elkaar uit.")

        tenants = _resolve_tenants(options.get("tenant"))
        today = timezone.localdate()
        total = 0

        for tenant in tenants:
            stuck = list(
                OrderSchedule.objects.for_tenant(tenant)
                .filter(is_active=True, next_run_date__lt=today)
                .select_related("customer", "template__pickup_location")
                .order_by("next_run_date", "id")
            )
            if not stuck:
                continue
            total += len(stuck)
            self.stdout.write(f"[{tenant.slug}] {len(stuck)} vastzitter(s):")
            for schedule in stuck:
                self._handle_schedule(schedule, today, apply_changes=apply_changes)

        if total == 0:
            self.stdout.write("Geen vastzitters gevonden.")
        elif not apply_changes:
            self.stdout.write("Droogloop: er is niets gewijzigd. Gebruik --apply om te schrijven.")

    def _handle_schedule(
        self, schedule: OrderSchedule, today: date, *, apply_changes: bool
    ) -> None:
        """Toon (en bij --apply: zet) de voorgestelde datum voor een vastzitter.

        Een schedule die de service weigert (volle dag, gesloten weekdag, kapotte
        config) levert een nette regel op en laat de rest gewoon doorlopen: een
        herstelronde mag niet halverwege stoppen op één moeilijk geval.
        """
        customer = schedule.customer.name if schedule.customer else "onbekende klant"
        old_date = schedule.next_run_date

        try:
            proposed = first_run_after(
                frequency=schedule.frequency,
                weekday_mask=schedule.weekday_mask,
                interval_days=schedule.interval_days,
                from_date=old_date,
                until_date=today,
            )
        except ValueError as exc:
            self.stdout.write(f"  #{schedule.id} {customer}: {old_date} -> GEEN DATUM ({exc})")
            return

        if not apply_changes:
            self.stdout.write(f"  #{schedule.id} {customer}: {old_date} -> {proposed}")
            return

        try:
            update_next_run_date(schedule, proposed)
        except Exception as exc:  # noqa: BLE001 - elke weigering is hier informatie
            self.stdout.write(
                f"  #{schedule.id} {customer}: {old_date} -> {proposed} GEWEIGERD ({exc})"
            )
            return
        self.stdout.write(f"  #{schedule.id} {customer}: {old_date} -> {proposed} VERZET")


def _resolve_tenants(slug: str | None) -> list[Tenant]:
    """Tenants om te doorlopen; een onbekende slug is een fout, geen lege run."""
    if not slug:
        return list(Tenant.objects.all().order_by("slug"))
    tenants = list(Tenant.objects.filter(slug=slug))
    if not tenants:
        raise CommandError(f"Tenant met slug '{slug}' niet gevonden.")
    return tenants

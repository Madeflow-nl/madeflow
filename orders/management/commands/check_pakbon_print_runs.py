"""Bewaking van de pakbon-print-agent: mail de bakker bij een gemiste ophaalronde.

Draait via cron om 05:30 en 06:30 (``scripts/crontab``; de tweede run is de
hertry als de mail om 05:30 faalde). Voor elke tenant met een
actieve print-agent zonder ``PakbonPrintRun`` op de dag: een keer per dag een
mail naar de bakker (dedupe via ``PakbonPrintAlarm``). No-op voor tenants
zonder agent. Faalt non-zero als een mail niet verstuurd kon worden, zodat de
cron-faal-hook het vangt; de marker is dan al teruggedraaid.

Gebruik:

    python manage.py check_pakbon_print_runs
    python manage.py check_pakbon_print_runs --dry-run
    python manage.py check_pakbon_print_runs --datum 2026-09-19
"""

from __future__ import annotations

from datetime import date
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.utils import timezone

from orders.services.pakbon_print_run import (
    heeft_run_voor_dag,
    meld_gemiste_ophaalronde,
    tenants_met_actieve_agent,
)


class Command(BaseCommand):
    help = "Mail de bakker als de pakbonnen van vandaag niet door de print-agent zijn opgehaald."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Toon welke tenants een ronde missen; mail en markeer niets.",
        )
        parser.add_argument(
            "--datum",
            type=date.fromisoformat,
            default=None,
            help="Dag om te controleren (YYYY-MM-DD); standaard vandaag in lokale tijd.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        datum: date = options["datum"] or timezone.localdate()
        if datum > timezone.localdate() and not options["dry_run"]:
            raise CommandError(
                "Een datum in de toekomst kan alleen met --dry-run: een echte run zou de "
                "dedupe-marker van die dag verbruiken en de mail van die ochtend stil houden."
            )
        gemist = [
            tenant
            for tenant in tenants_met_actieve_agent()
            if not heeft_run_voor_dag(tenant, datum)
        ]
        if not gemist:
            self.stdout.write(self.style.SUCCESS(f"Alle ophaalrondes van {datum} zijn geweest."))
            return

        namen = ", ".join(tenant.slug for tenant in gemist)
        if options["dry_run"]:
            self.stdout.write(self.style.WARNING(f"[dry-run] Geen ophaalronde op {datum}: {namen}"))
            return

        mislukt: list[str] = []
        gemeld: list[str] = []
        for tenant in gemist:
            uitkomst = meld_gemiste_ophaalronde(tenant=tenant, datum=datum)
            self.stdout.write(f"{tenant.slug}: {uitkomst}")
            if uitkomst == "mail_mislukt":
                mislukt.append(tenant.slug)
            elif uitkomst == "gemeld":
                gemeld.append(tenant.slug)

        if mislukt:
            raise CommandError(
                f"De gemist-mail voor {', '.join(mislukt)} kon niet verstuurd worden; "
                "de marker is teruggedraaid, de volgende run probeert opnieuw."
            )
        if gemeld:
            self.stdout.write(
                self.style.SUCCESS(f"Gemiste ophaalronde gemeld voor: {', '.join(gemeld)}")
            )
        else:
            self.stdout.write(f"Geen nieuwe meldingen; al gemeld of geen ontvanger: {namen}")

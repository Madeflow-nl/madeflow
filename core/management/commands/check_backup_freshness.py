"""Cron-command voor de backup-versheid-bewaking (zie core/services/backup_monitor.py).

Gebruik:

    python manage.py check_backup_freshness
    python manage.py check_backup_freshness --max-age-hours 2 --backup-dir /app/backups
    python manage.py check_backup_freshness --drill-reminder
    python manage.py check_backup_freshness --report-failure "lege dump verwijderd"

Draait alleen scherp als env-vlag ``BACKUP_MONITOR_ENABLED=1`` gezet is (alleen
prod); anders een no-op met exit 0, zodat de feature-server zonder verse
backups geen vals alarm geeft. Exit-codes: 0 gezond of no-op, 1 alarm of
onverwachte fout (fail-closed).

Twee neven-modes (ook achter de vlag): ``--drill-reminder`` stuurt de
kwartaal-herinnering voor de restore-drill; ``--report-failure REDEN`` meldt een
mislukte backup-run direct aan Sentry (aangeroepen door ``backup_db.sh``).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.utils import timezone

from core.services.backup_monitor import (
    check_backup_freshness,
    process_backup_status,
    report_backup_failure,
    send_drill_reminder,
)


class Command(BaseCommand):
    help = "Controleer de versheid van de database-backups en alarmeer bij problemen."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--max-age-hours",
            type=int,
            default=2,
            help="Maximale leeftijd van de nieuwste dump in uren (default 2).",
        )
        parser.add_argument(
            "--backup-dir",
            type=str,
            default="/app/backups",
            help="Directory waar backup_db.sh de dumps schrijft (default /app/backups).",
        )
        parser.add_argument(
            "--drill-reminder",
            action="store_true",
            help="Stuur de kwartaal-herinnering voor de restore-drill i.p.v. de versheid-check.",
        )
        parser.add_argument(
            "--report-failure",
            type=str,
            default="",
            metavar="REDEN",
            help="Meld een mislukte backup-run direct aan Sentry (best effort, geen mail).",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        if os.environ.get("BACKUP_MONITOR_ENABLED") != "1":
            self.stdout.write("BACKUP_MONITOR_ENABLED staat niet op 1; check overgeslagen (no-op).")
            return

        if options["drill_reminder"]:
            send_drill_reminder()
            self.stdout.write(self.style.SUCCESS("Restore-drill-herinnering verstuurd."))
            return

        reason = options["report_failure"]
        if reason:
            report_backup_failure(reason)
            self.stdout.write(self.style.SUCCESS("Backup-faal gemeld aan Sentry."))
            return

        backup_dir = Path(options["backup_dir"])
        try:
            status = check_backup_freshness(
                backup_dir, max_age_hours=options["max_age_hours"], now=timezone.now()
            )
            process_backup_status(status, backup_dir)
        except Exception as exc:  # fail-closed: ook een onverwachte fout = exit 1
            raise CommandError(f"backup-check zelf gefaald: {exc}") from exc

        if not status.ok:
            raise CommandError(f"backup ongezond: {status.reason}")
        self.stdout.write(self.style.SUCCESS(f"OK: {status.newest_file}"))

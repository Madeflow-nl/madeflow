"""Sweep die wachtende bounce-meldingen alsnog verstuurt.

Een tijdelijke bounce meldt niet meteen: hij kan seconden later worden ingehaald
door een geslaagde bezorging van dezelfde mail (Outlook weigert op de ene MX en
accepteert op de volgende). Die inhaalslag zet de rij op SUPPRESSED. Wat na het
venster nog op PENDING staat is echt niet aangekomen en wordt hier gemeld.

Gebruik:

    python manage.py confirm_pending_bounce_alerts
    python manage.py confirm_pending_bounce_alerts --dry-run
"""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand, CommandParser

from notifications.services.pending_bounce_alerts import confirm_due_alerts


class Command(BaseCommand):
    help = "Meld tijdelijke bounces die niet alsnog zijn bezorgd."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Toon hoeveel er gemeld zou worden, zonder te melden.",
        )

    def handle(self, *args: Any, **options: dict[str, Any]) -> None:
        dry_run = bool(options.get("dry_run"))
        confirmed = confirm_due_alerts(dry_run=dry_run)
        suffix = " (dry-run)" if dry_run else ""
        self.stdout.write(f"Wachtende bounce-meldingen: {confirmed} gemeld{suffix}.")

"""Management command voor de dagelijkse platform-mail-digest (Laag 3).

Gedraaid via cron (COMMIT_7): elke nacht 00:00. Verstuurt 1 e-mail naar
``settings.PLATFORM_DIGEST_EMAIL`` met de bezorgstatus over alle LIVE-tenants
van de afgelopen 24u. Altijd versturen, ook bij "alles groen".

Gebruik:

    python manage.py send_mail_digest
    python manage.py send_mail_digest --window-hours 12
    python manage.py send_mail_digest --dry-run
"""

from __future__ import annotations

from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandParser

from core.logging import get_logger
from notifications.services import send_email
from notifications.services.mail_digest import build_mail_digest

logger = get_logger(__name__)


class Command(BaseCommand):
    help = "Verstuur de dagelijkse mail-digest aan PLATFORM_DIGEST_EMAIL."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--window-hours",
            type=int,
            default=24,
            help="Lengte van het venster in uren (default 24).",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Bouw de digest maar verstuur niets; print samenvatting.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        window_hours: int = options["window_hours"]
        dry_run: bool = options["dry_run"]

        recipient = settings.PLATFORM_DIGEST_EMAIL
        if not recipient:
            logger.warning("send_mail_digest_no_recipient")
            self.stdout.write(self.style.WARNING("PLATFORM_DIGEST_EMAIL is leeg, niets verstuurd."))
            return

        data = build_mail_digest(window_hours=window_hours)
        subject = (
            f"[MadeFlow] Mail-digest {window_hours}u "
            f"- {data.total_verstuurd} verstuurd, {data.total_problemen} problemen"
        )

        if dry_run:
            self.stdout.write(self.style.SUCCESS(f"[dry-run] {subject}"))
            self.stdout.write(
                f"  {len(data.tenants)} tenant(s), {len(data.problem_tenants)} probleem-tenant(s)"
            )
            return

        success = send_email(
            template_name="emails/platform_mail_digest.html",
            context={"subject": subject, "data": data},
            recipient_email=recipient,
            email_type="platform_mail_digest",
        )

        if success:
            logger.info(
                "send_mail_digest_sent",
                extra={
                    "recipient": recipient,
                    "tenants": len(data.tenants),
                    "problems": data.total_problemen,
                },
            )
            self.stdout.write(self.style.SUCCESS(f"Verstuurd naar {recipient}: {subject}"))
        else:
            logger.warning("send_mail_digest_failed", extra={"recipient": recipient})
            self.stdout.write(self.style.ERROR("Versturen mislukt - check logs."))

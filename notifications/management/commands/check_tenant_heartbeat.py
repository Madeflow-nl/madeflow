"""Intraday-hartslagalarm: mail ALLEEN bij een afwijkend bestelvolume.

Draait via cron om 11:00 en 17:00 (``run_cron_command.sh``). Vergelijkt het volume
van vandaag-tot-nu met de baseline tot dezelfde tijd op de 4 vorige zelfde-weekdagen
(dagdeel-baseline: een rustige ochtend is geen vals alarm). Maximaal 1 mail per tenant
per dag (``HeartbeatAlarm``-dedupe, race-veilig via ``get_or_create``).

Faalt non-zero als de mail niet verstuurd kan worden (de cron-faal-hook vangt het);
de net-aangemaakte dedupe-markers worden dan teruggedraaid zodat de 17:00-run hertryt.

Gebruik:

    python manage.py check_tenant_heartbeat
    python manage.py check_tenant_heartbeat --dry-run
"""

from __future__ import annotations

from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.utils import timezone

from core.logging import get_logger
from notifications.models import HeartbeatAlarm
from notifications.services import send_email
from notifications.services.heartbeat import STATE_DEVIATION, build_heartbeat

logger = get_logger(__name__)


class Command(BaseCommand):
    help = "Intraday-hartslagalarm: mail bij afwijkend bestelvolume (max 1x/tenant/dag)."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Bepaal de afwijkingen maar mail/markeer niets; print samenvatting.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        now = timezone.localtime()
        today = now.date()
        rows = build_heartbeat(reference_date=today, as_of=now.time())
        deviations = [r for r in rows if r.state == STATE_DEVIATION]

        if not deviations:
            logger.info("heartbeat_intraday_ok")
            self.stdout.write(self.style.SUCCESS("Geen afwijking."))
            return

        if options["dry_run"]:
            names = ", ".join(d.tenant_name for d in deviations)
            self.stdout.write(self.style.WARNING(f"[dry-run] Afwijking: {names}"))
            return

        # Race-veilige dedupe: get_or_create per tenant/dag; alleen NIEUWE afwijkingen
        # (created=True) mailen. Markers worden teruggedraaid als de mail faalt.
        new_deviations = []
        created_marker_pks = []
        for dev in deviations:
            _marker, created = HeartbeatAlarm.objects.get_or_create(
                tenant_id=dev.tenant_id, date=today
            )
            if created:
                new_deviations.append(dev)
                created_marker_pks.append(_marker.pk)

        if not new_deviations:
            logger.info("heartbeat_intraday_already_alerted")
            self.stdout.write("Afwijking(en), maar vandaag al gemeld.")
            return

        recipient = settings.PLATFORM_DIGEST_EMAIL
        if not recipient:
            HeartbeatAlarm.objects.filter(pk__in=created_marker_pks).delete()
            logger.warning("heartbeat_intraday_no_recipient")
            self.stdout.write(self.style.WARNING("PLATFORM_DIGEST_EMAIL leeg, niets verstuurd."))
            return

        subject = (
            f"[MadeFlow] Hartslag-alarm: {len(new_deviations)} tenant(s) "
            "met afwijkend bestelvolume"
        )
        success = send_email(
            template_name="emails/heartbeat_alarm.html",
            context={"subject": subject, "deviations": new_deviations, "checked_at": now},
            recipient_email=recipient,
            email_type="heartbeat_alarm",
        )

        if not success:
            # Rollback markers zodat de volgende run (17:00) opnieuw probeert.
            HeartbeatAlarm.objects.filter(pk__in=created_marker_pks).delete()
            logger.warning("heartbeat_intraday_mail_failed", extra={"recipient": recipient})
            raise CommandError("Hartslag-alarm-mail mislukt - check logs.")

        logger.info("heartbeat_intraday_alerted", extra={"count": len(new_deviations)})
        self.stdout.write(
            self.style.SUCCESS(
                f"Alarm verstuurd naar {recipient}: {len(new_deviations)} tenant(s)."
            )
        )

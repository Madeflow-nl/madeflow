"""Backup-versheid-bewaking: fail-closed check op de nieuwste database-dump.

``scripts/backup_db.sh`` kan zichzelf niet melden als het crasht (falen landt
alleen in backup.log). Deze service oordeelt van buitenaf: is de nieuwste
``dump_*.sql.gz.age`` vers, aanwezig en niet leeg? Incident-state leeft in een
marker-file (``.backup_alert_active``) in de backup-dir: één alarm per
incident (overgang gezond -> kapot), één herstel-melding (kapot -> gezond).
Volgorde bij alarm: Sentry eerst, dan de marker, mail als laatste (best
effort) zodat een stuk mailpad de incident-state niet corrumpeert.
Media-tarballs (1x per dag) tellen bewust niet mee: altijd vals alarm op een
2-uurs drempel.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import sentry_sdk
from django.conf import settings

from core.logging import get_logger
from notifications.services import send_email

logger = get_logger(__name__)

MARKER_FILENAME = ".backup_alert_active"
# .age: de dumps zijn client-side versleuteld met age (zie backup_db.sh).
DUMP_PATTERN = "dump_*.sql.gz.age"


@dataclass(frozen=True)
class BackupStatus:
    """Versheid-oordeel over de backup-directory."""

    ok: bool
    reason: str
    newest_file: Path | None = None
    age_hours: float | None = None
    size_bytes: int | None = None


def check_backup_freshness(backup_dir: Path, max_age_hours: int, now: datetime) -> BackupStatus:
    """Pure functie: beoordeel de nieuwste dump. Geen side-effects.

    Fail-closed: een ontbrekende directory (verkeerd gemount volume), geen
    dumps of een lege dump is altijd een alarm, nooit een stil OK.
    """
    if not backup_dir.is_dir():
        return BackupStatus(ok=False, reason=f"backup-directory ontbreekt: {backup_dir}")

    dumps = list(backup_dir.glob(DUMP_PATTERN))
    if not dumps:
        return BackupStatus(ok=False, reason=f"geen enkele dump aanwezig in {backup_dir}")

    newest = max(dumps, key=lambda p: p.stat().st_mtime)
    stat = newest.stat()
    age_hours = (now.timestamp() - stat.st_mtime) / 3600.0

    if stat.st_size == 0:
        return BackupStatus(False, f"nieuwste dump is 0 bytes: {newest.name}", newest, age_hours, 0)
    if age_hours > max_age_hours:
        reason = (
            f"nieuwste dump is {age_hours:.1f} uur oud "
            f"(drempel {max_age_hours} uur): {newest.name}"
        )
        return BackupStatus(False, reason, newest, age_hours, stat.st_size)
    return BackupStatus(True, "", newest, age_hours, stat.st_size)


def process_backup_status(status: BackupStatus, backup_dir: Path) -> None:
    """Meld op incident-overgangen: één alarm per incident, één herstel-melding."""
    marker = backup_dir / MARKER_FILENAME
    incident_active = marker.exists()

    if not status.ok:
        if incident_active:
            logger.info("backup_alarm_loopt_al", reason=status.reason)
            return
        sentry_sdk.capture_message(f"Backup-alarm: {status.reason}", level="error")
        _write_marker(marker, status)
        _send_platform_mail(status, recovered=False)
        return

    if incident_active:
        sentry_sdk.capture_message("Backup hersteld: nieuwste dump is weer gezond", level="info")
        _remove_marker(marker)
        _send_platform_mail(status, recovered=True)


def report_backup_failure(reason: str) -> None:
    """Direct best-effort Sentry-signaal vanuit ``backup_db.sh`` bij een mislukte run.

    Bewust GEEN mail en GEEN incident-marker: de marker hoort bij
    ``process_backup_status`` (de uurlijkse versheid-check), die de
    gezaghebbende mail-alarm met één-melding-per-incident verzorgt. Een
    mislukte dump-poging terwijl de vórige dump nog vers is, zou via die marker
    anders een valse "hersteld"-mail uitlokken. Sentry groepeert herhaalde
    events, dus geen mail-spam; dit geeft alleen een snel forensisch spoor naast
    de versheid-check, die het binnen de drempel alsnog als mail-alarm vangt.
    """
    sentry_sdk.capture_message(f"Backup-run mislukt: {reason}", level="error")


def _platform_recipient(email_type: str) -> str:
    """De platform-ontvanger, of leeg als die niet bewust is ingesteld.

    Er is geen ingebakken default meer: leeg = niets versturen (fail-closed). Omdat
    een stil backup-alarm gevaarlijk is, logt dat op error zodat het zichtbaar wordt.
    """
    recipient: str = getattr(settings, "PLATFORM_DIGEST_EMAIL", "") or ""
    if not recipient:
        logger.error("platform_ontvanger_ontbreekt", email_type=email_type)
    return recipient


def send_drill_reminder() -> None:
    """Kwartaal-herinnering voor de restore-drill naar ``PLATFORM_DIGEST_EMAIL``.

    Platform-route (geen tenant-routing), zelfde patroon als het backup-alarm.
    Best effort: een mislukte mail mag de cron-run niet laten crashen.
    Zonder ingestelde ontvanger wordt niets verstuurd.
    """
    recipient = _platform_recipient("platform_backup_drill_reminder")
    if not recipient:
        return
    subject = "[MadeFlow] Tijd voor de restore-drill (kwartaal)"
    try:
        send_email(
            template_name="emails/backup_drill_reminder.html",
            context={"subject": subject},
            recipient_email=recipient,
            email_type="platform_backup_drill_reminder",
        )
    except Exception:
        logger.exception("backup_drill_reminder_mail_mislukt")


def _write_marker(marker: Path, status: BackupStatus) -> None:
    """Zet de incident-marker; falen (bijv. ontbrekende dir) is geen reden om te stoppen."""
    try:
        marker.write_text(f"alarm: {status.reason}\n")
    except OSError:
        # Liever dubbel alarm bij de volgende run dan een stille crash hier.
        logger.warning("backup_marker_niet_schrijfbaar", marker=str(marker))


def _remove_marker(marker: Path) -> None:
    try:
        marker.unlink(missing_ok=True)
    except OSError:
        logger.warning("backup_marker_niet_verwijderbaar", marker=str(marker))


def _send_platform_mail(status: BackupStatus, *, recovered: bool) -> None:
    """Mail naar PLATFORM_DIGEST_EMAIL via de platform-route (geen tenant-routing).

    Best effort: Sentry-capture en marker zijn dan al gebeurd; een stuk mailpad
    mag het alarm niet alsnog laten verdwijnen. Zonder ingestelde ontvanger wordt
    niets verstuurd; Sentry en marker blijven dan het enige spoor.
    """
    recipient = _platform_recipient("platform_backup_alert")
    if not recipient:
        return
    if recovered:
        subject = "[MadeFlow] Backup hersteld: dumps zijn weer vers"
    else:
        subject = f"[MadeFlow] BACKUP-ALARM: {status.reason}"
    try:
        send_email(
            template_name="emails/backup_alert.html",
            context={"subject": subject, "status": status, "recovered": recovered},
            recipient_email=recipient,
            email_type="platform_backup_alert",
        )
    except Exception:
        logger.exception("backup_alert_mail_mislukt", recovered=recovered)

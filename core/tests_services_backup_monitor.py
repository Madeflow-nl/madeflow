"""Tests voor de backup-versheid-bewaking (service + management command).

Bewust bare ``TestCase`` (geen ``MadeFlowTestCase``): de bewaking leest alleen
het bestandssysteem en kent geen tenant-data; een schone DB volstaat. Tijd gaat
via de ``now``-parameter van de service en expliciet gezette mtimes, dus de
determinisme-guardrail blijft buiten beeld.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from datetime import UTC, datetime, timedelta
from io import StringIO
from pathlib import Path
from unittest.mock import MagicMock, patch

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.template.loader import render_to_string
from django.test import TestCase, override_settings

from core.services.backup_monitor import (
    MARKER_FILENAME,
    BackupStatus,
    check_backup_freshness,
    process_backup_status,
    report_backup_failure,
    send_drill_reminder,
)

NOW = datetime(2026, 6, 11, 12, 0, tzinfo=UTC)


class BackupDirMixin(TestCase):
    """Tmpdir-fixture met helpers voor dumps met expliciete mtime."""

    def setUp(self) -> None:
        super().setUp()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.backup_dir = Path(self._tmp.name)

    def make_dump(self, name: str, *, age_hours: float, size: int = 1024) -> Path:
        """Schrijf een dump-bestand en zet de mtime op NOW - age_hours."""
        path = self.backup_dir / name
        path.write_bytes(b"x" * size)
        mtime = (NOW - timedelta(hours=age_hours)).timestamp()
        os.utime(path, (mtime, mtime))
        return path

    @property
    def marker(self) -> Path:
        return self.backup_dir / MARKER_FILENAME


class CheckBackupFreshnessTests(BackupDirMixin):
    """Pure functie: versheid-oordeel zonder side-effects."""

    def check(self) -> BackupStatus:
        return check_backup_freshness(self.backup_dir, max_age_hours=2, now=NOW)

    def test_fresh_backup_is_ok(self) -> None:
        """(a) Verse backup = OK, ook met een oude dump ernaast (nieuwste telt)."""
        self.make_dump("dump_20260605T060000Z.sql.gz.age", age_hours=150)
        self.make_dump("dump_20260611T110000Z.sql.gz.age", age_hours=1)
        status = self.check()
        self.assertTrue(status.ok)
        self.assertEqual(status.reason, "")

    def test_stale_backup_is_alarm(self) -> None:
        """(b) Nieuwste backup ouder dan de drempel = alarm."""
        self.make_dump("dump_20260611T060000Z.sql.gz.age", age_hours=6)
        status = self.check()
        self.assertFalse(status.ok)
        self.assertIn("uur oud", status.reason)

    def test_dir_without_dumps_is_alarm(self) -> None:
        """(c) Geen dumps = alarm; een media-tarball telt bewust niet mee."""
        self.make_dump("media_20260611T113000Z.tar.gz.age", age_hours=0.5)
        status = self.check()
        self.assertFalse(status.ok)
        self.assertIn("geen enkele dump", status.reason)

    def test_missing_dir_is_alarm(self) -> None:
        """(c) Afwezige backup-directory (verkeerd gemount volume) = alarm."""
        status = check_backup_freshness(self.backup_dir / "weg", max_age_hours=2, now=NOW)
        self.assertFalse(status.ok)
        self.assertIn("ontbreekt", status.reason)

    def test_zero_byte_dump_is_alarm(self) -> None:
        """(d) Nieuwste backup van 0 bytes = alarm."""
        self.make_dump("dump_20260611T110000Z.sql.gz.age", age_hours=1, size=0)
        status = self.check()
        self.assertFalse(status.ok)
        self.assertIn("0 bytes", status.reason)


@override_settings(PLATFORM_DIGEST_EMAIL="ops@madeflow.nl")
@patch("core.services.backup_monitor.send_email", return_value=True)
@patch("core.services.backup_monitor.sentry_sdk.capture_message")
class ProcessBackupStatusTests(BackupDirMixin):
    """Incident-overgangen via de marker-file: één melding per incident."""

    UNHEALTHY = BackupStatus(ok=False, reason="nieuwste dump is 6.0 uur oud")
    HEALTHY = BackupStatus(ok=True, reason="")

    def test_alarm_fires_once(self, mock_sentry: MagicMock, mock_mail: MagicMock) -> None:
        """(e) Alarm-pad: Sentry-capture en mail precies één keer + marker gezet."""
        process_backup_status(self.UNHEALTHY, self.backup_dir)
        mock_sentry.assert_called_once()
        self.assertEqual(mock_sentry.call_args.kwargs["level"], "error")
        mock_mail.assert_called_once()
        kwargs = mock_mail.call_args.kwargs
        self.assertEqual(kwargs["recipient_email"], "ops@madeflow.nl")
        self.assertNotIn("tenant", kwargs)  # platform-route, geen tenant-routing
        self.assertTrue(self.marker.exists())

    def test_repeat_run_is_silent(self, mock_sentry: MagicMock, mock_mail: MagicMock) -> None:
        """(f) Tweede ongezonde run met marker aanwezig = géén nieuwe melding."""
        self.marker.write_text("alarm")
        process_backup_status(self.UNHEALTHY, self.backup_dir)
        mock_sentry.assert_not_called()
        mock_mail.assert_not_called()
        self.assertTrue(self.marker.exists())

    def test_recovery_mails_once(self, mock_sentry: MagicMock, mock_mail: MagicMock) -> None:
        """(g) Gezonde run met marker = herstel-mail + marker verwijderd."""
        self.marker.write_text("alarm")
        process_backup_status(self.HEALTHY, self.backup_dir)
        mock_sentry.assert_called_once()
        self.assertEqual(mock_sentry.call_args.kwargs["level"], "info")
        mock_mail.assert_called_once()
        self.assertFalse(self.marker.exists())

    def test_healthy_idle_is_silent(self, mock_sentry: MagicMock, mock_mail: MagicMock) -> None:
        """(a) Gezond zonder lopend incident = geen melding."""
        process_backup_status(self.HEALTHY, self.backup_dir)
        mock_sentry.assert_not_called()
        mock_mail.assert_not_called()

    def test_mail_failure_keeps_state(self, mock_sentry: MagicMock, mock_mail: MagicMock) -> None:
        """Mail-route stuk tijdens alarm: Sentry al gebeurd, marker blijft staan."""
        mock_mail.side_effect = RuntimeError("mailgun down")
        process_backup_status(self.UNHEALTHY, self.backup_dir)
        mock_sentry.assert_called_once()
        self.assertTrue(self.marker.exists())


@override_settings(PLATFORM_DIGEST_EMAIL="")
@patch("core.services.backup_monitor.send_email", return_value=True)
@patch("core.services.backup_monitor.sentry_sdk.capture_message")
class LegeOntvangerTests(BackupDirMixin):
    """Zonder ingestelde ontvanger: geen mail, wel Sentry, marker en een error-log."""

    def test_alarm_zonder_ontvanger_mailt_niet_maar_blijft_zichtbaar(
        self, mock_sentry: MagicMock, mock_mail: MagicMock
    ) -> None:
        with self.assertLogs("core.services.backup_monitor", level="ERROR") as logs:
            process_backup_status(BackupStatus(ok=False, reason="dump 6 uur oud"), self.backup_dir)
        mock_mail.assert_not_called()
        mock_sentry.assert_called_once()
        self.assertTrue(self.marker.exists())
        self.assertIn("platform_ontvanger_ontbreekt", logs.output[0])

    def test_drill_reminder_zonder_ontvanger_mailt_niet(
        self, mock_sentry: MagicMock, mock_mail: MagicMock
    ) -> None:
        with self.assertLogs("core.services.backup_monitor", level="ERROR"):
            send_drill_reminder()
        mock_mail.assert_not_called()


class PlatformOntvangerDefaultTests(TestCase):
    """De publieke code bakt geen beheeradres in: zonder env is de ontvanger leeg."""

    def test_default_is_leeg_zonder_env(self) -> None:
        code = (
            "import environ\n"
            "environ.Env.read_env = classmethod(lambda cls, *a, **k: None)\n"
            "import bakery_backoffice.settings.base as b\n"
            "print(repr(b.PLATFORM_DIGEST_EMAIL))\n"
        )
        result = subprocess.run(  # noqa: S603 - vaste code, eigen interpreter
            [sys.executable, "-c", code],
            check=True,
            capture_output=True,
            text=True,
            timeout=60,
            cwd=Path(settings.BASE_DIR),
            env={"PATH": os.environ["PATH"], "SECRET_KEY": "test-only"},
        )
        self.assertEqual(result.stdout.strip().splitlines()[-1], "''")


@patch("core.services.backup_monitor.send_email", return_value=True)
@patch("core.services.backup_monitor.sentry_sdk.capture_message")
class ReportBackupFailureTests(BackupDirMixin):
    """Directe faal-melding vanuit backup_db.sh: Sentry-only, geen mail, geen marker."""

    def test_fires_sentry_error_only(self, mock_sentry: MagicMock, mock_mail: MagicMock) -> None:
        report_backup_failure("lege dump verwijderd")
        mock_sentry.assert_called_once()
        self.assertEqual(mock_sentry.call_args.kwargs["level"], "error")
        self.assertIn("lege dump", mock_sentry.call_args.args[0])
        mock_mail.assert_not_called()  # versheid-check bezit de mail-alarm, niet deze hook
        self.assertFalse(self.marker.exists())  # raakt de incident-marker bewust niet


@override_settings(PLATFORM_DIGEST_EMAIL="ops@madeflow.nl")
@patch("core.services.backup_monitor.send_email", return_value=True)
class SendDrillReminderTests(TestCase):
    """Kwartaal-reminder: platform-mailroute naar PLATFORM_DIGEST_EMAIL, geen tenant."""

    def test_sends_platform_mail(self, mock_mail: MagicMock) -> None:
        send_drill_reminder()
        mock_mail.assert_called_once()
        kwargs = mock_mail.call_args.kwargs
        self.assertEqual(kwargs["recipient_email"], "ops@madeflow.nl")
        self.assertEqual(kwargs["template_name"], "emails/backup_drill_reminder.html")
        self.assertNotIn("tenant", kwargs)  # platform-route, geen tenant-routing

    def test_mail_failure_is_swallowed(self, mock_mail: MagicMock) -> None:
        """Best effort: een stuk mailpad mag de cron-run niet laten crashen."""
        mock_mail.side_effect = RuntimeError("mailgun down")
        send_drill_reminder()  # mag niet raisen


@override_settings(PLATFORM_DIGEST_EMAIL="ops@madeflow.nl")
@patch("core.services.backup_monitor.send_email", return_value=True)
@patch("core.services.backup_monitor.sentry_sdk.capture_message")
class CheckBackupFreshnessCommandTests(BackupDirMixin):
    """Management command: env-vlag, exit-codes, dunne wrapper."""

    def call(self) -> StringIO:
        out = StringIO()
        call_command("check_backup_freshness", "--backup-dir", str(self.backup_dir), stdout=out)
        return out

    def test_flag_absent_is_noop(self, mock_sentry: MagicMock, mock_mail: MagicMock) -> None:
        """(i) Vlag niet gezet = no-op, exit 0, melding op stdout."""
        clean_env = {k: v for k, v in os.environ.items() if k != "BACKUP_MONITOR_ENABLED"}
        with patch.dict(os.environ, clean_env, clear=True):
            out = self.call()
        self.assertIn("overgeslagen", out.getvalue())
        mock_sentry.assert_not_called()
        mock_mail.assert_not_called()

    @patch.dict(os.environ, {"BACKUP_MONITOR_ENABLED": "0"})
    def test_flag_zero_is_noop(self, mock_sentry: MagicMock, mock_mail: MagicMock) -> None:
        """(i) Vlag op "0" = no-op, exit 0, geen mail en geen Sentry."""
        out = self.call()
        self.assertIn("overgeslagen", out.getvalue())
        mock_sentry.assert_not_called()
        mock_mail.assert_not_called()

    @patch.dict(os.environ, {"BACKUP_MONITOR_ENABLED": "1"})
    def test_healthy_exits_zero(self, mock_sentry: MagicMock, mock_mail: MagicMock) -> None:
        """Verse dump = exit 0, geen melding."""
        (self.backup_dir / "dump_x.sql.gz.age").write_bytes(b"x" * 1024)  # mtime = nu, ~0 uur oud
        self.assertIn("OK", self.call().getvalue())
        mock_mail.assert_not_called()

    @patch.dict(os.environ, {"BACKUP_MONITOR_ENABLED": "1"})
    def test_unhealthy_exits_one(self, mock_sentry: MagicMock, mock_mail: MagicMock) -> None:
        """Lege dir = alarm + exit-code 1 (CommandError)."""
        with self.assertRaises(CommandError):
            self.call()
        mock_sentry.assert_called_once()
        mock_mail.assert_called_once()

    @patch.dict(os.environ, {"BACKUP_MONITOR_ENABLED": "1"})
    @patch(
        "core.management.commands.check_backup_freshness.check_backup_freshness",
        side_effect=RuntimeError("boem"),
    )
    def test_exception_exits_one(
        self, mock_check: MagicMock, mock_sentry: MagicMock, mock_mail: MagicMock
    ) -> None:
        """(h) Onverwachte exception in de check = exit-code 1 (fail-closed)."""
        with self.assertRaises(CommandError):
            self.call()

    @patch.dict(os.environ, {"BACKUP_MONITOR_ENABLED": "1"})
    def test_drill_reminder_mode(self, mock_sentry: MagicMock, mock_mail: MagicMock) -> None:
        """--drill-reminder = mail versturen, exit 0, geen versheid-check."""
        out = StringIO()
        call_command("check_backup_freshness", "--drill-reminder", stdout=out)
        mock_mail.assert_called_once()
        self.assertIn("herinnering", out.getvalue().lower())

    @patch.dict(os.environ, {"BACKUP_MONITOR_ENABLED": "1"})
    def test_report_failure_mode(self, mock_sentry: MagicMock, mock_mail: MagicMock) -> None:
        """--report-failure = Sentry-error, exit 0, bewust geen mail."""
        out = StringIO()
        call_command("check_backup_freshness", "--report-failure", "lege dump", stdout=out)
        mock_sentry.assert_called_once()
        self.assertEqual(mock_sentry.call_args.kwargs["level"], "error")
        mock_mail.assert_not_called()

    def test_drill_reminder_respects_flag(
        self, mock_sentry: MagicMock, mock_mail: MagicMock
    ) -> None:
        """(i) Neven-modes vallen ook onder de vlag: vlag uit = no-op, geen mail."""
        clean_env = {k: v for k, v in os.environ.items() if k != "BACKUP_MONITOR_ENABLED"}
        with patch.dict(os.environ, clean_env, clear=True):
            out = StringIO()
            call_command("check_backup_freshness", "--drill-reminder", stdout=out)
        self.assertIn("overgeslagen", out.getvalue())
        mock_mail.assert_not_called()


class BackupAlertTemplateTests(TestCase):
    """Template rendert voor alarm én herstel (send_email is elders gemockt)."""

    def render(self, status: BackupStatus, *, recovered: bool) -> str:
        context = {"subject": "Test", "status": status, "recovered": recovered}
        return render_to_string("emails/backup_alert.html", context)

    def test_alarm_render(self) -> None:
        status = BackupStatus(False, "te oud", Path("/app/backups/dump_x.sql.gz.age"), 6.0, 1024)
        html = self.render(status, recovered=False)
        self.assertIn("Backup-alarm", html)
        self.assertIn("dump_x.sql.gz.age", html)

    def test_recovery_render_without_file_info(self) -> None:
        html = self.render(BackupStatus(True, ""), recovered=True)
        self.assertIn("Backup hersteld", html)
        self.assertIn("geen", html)


class BackupDrillReminderTemplateTests(TestCase):
    """Kwartaal-reminder-template rendert en verwijst naar het runbook."""

    def test_render(self) -> None:
        html = render_to_string("emails/backup_drill_reminder.html", {"subject": "Test"})
        self.assertIn("restore-drill", html)
        self.assertIn("backup-restore.md", html)

"""Tests voor het cleanup_old_activity_logs-command (observability COMMIT_12).

Borgt: dry-run verandert niets, --apply verwijdert alleen ActivityLog ouder dan de
bewaartermijn (12 mnd / 365 dagen), recente entries blijven, en AuditLog (de
financiele trail) blijft buiten schot. FrozenTimeMixin voor de grens.
"""

from __future__ import annotations

from datetime import timedelta
from io import StringIO

from django.contrib.contenttypes.models import ContentType
from django.core.management import call_command
from django.utils import timezone

from core.models.activity import ActivityLog
from core.models.audit_log import ActorType, AuditLog
from core.test_base import FrozenTimeMixin, MadeFlowTestCase


class CleanupOldActivityLogsTests(FrozenTimeMixin, MadeFlowTestCase):
    def _activity_aged(self, *, days_ago: int) -> ActivityLog:
        entry = ActivityLog.objects.create(
            tenant=self.tenant, actor=None, action="test", target_type="tenant"
        )
        # created_at is auto_now_add; update() omzeilt dat voor een vaste leeftijd.
        ts = timezone.now() - timedelta(days=days_ago)
        ActivityLog.objects.filter(pk=entry.pk).update(created_at=ts)
        return entry

    def _auditlog_aged(self, *, days_ago: int) -> AuditLog:
        entry = AuditLog.objects.create(
            tenant=self.tenant,
            target_content_type=ContentType.objects.get_for_model(self.tenant.__class__),
            target_id=self.tenant.pk,
            actor_type=ActorType.STAFF,
            action="test",
            field_changes={},
        )
        ts = timezone.now() - timedelta(days=days_ago)
        AuditLog.objects.filter(pk=entry.pk).update(timestamp=ts)
        return entry

    def test_dry_run_counts_but_keeps(self) -> None:
        old = self._activity_aged(days_ago=400)
        recent = self._activity_aged(days_ago=100)
        out = StringIO()
        call_command("cleanup_old_activity_logs", stdout=out)
        self.assertIn("DRY-RUN", out.getvalue())
        self.assertIn("1", out.getvalue())  # 1 oude entry geteld
        # Niets verwijderd in dry-run.
        self.assertTrue(ActivityLog.objects.filter(pk=old.pk).exists())
        self.assertTrue(ActivityLog.objects.filter(pk=recent.pk).exists())

    def test_apply_deletes_only_old(self) -> None:
        old = self._activity_aged(days_ago=400)
        recent = self._activity_aged(days_ago=100)
        out = StringIO()
        call_command("cleanup_old_activity_logs", "--apply", stdout=out)
        self.assertIn("Verwijderd: 1", out.getvalue())
        self.assertFalse(ActivityLog.objects.filter(pk=old.pk).exists())
        self.assertTrue(ActivityLog.objects.filter(pk=recent.pk).exists())

    def test_apply_leaves_auditlog_untouched(self) -> None:
        old_activity = self._activity_aged(days_ago=400)
        old_audit = self._auditlog_aged(days_ago=400)
        call_command("cleanup_old_activity_logs", "--apply", stdout=StringIO())
        self.assertFalse(ActivityLog.objects.filter(pk=old_activity.pk).exists())
        # AuditLog (financiele trail) blijft, ook al is hij even oud.
        self.assertTrue(AuditLog.objects.filter(pk=old_audit.pk).exists())

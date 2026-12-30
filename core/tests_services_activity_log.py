"""geen_audit: binnen het blok legt log_activity niets vast (ADR-0027, rekenblad-voorbeeld)."""

from __future__ import annotations

from core.models import ActivityLog
from core.services.activity_log import geen_audit, log_activity
from core.test_base import MadeFlowTestCase


class GeenAuditTests(MadeFlowTestCase):
    def _log(self) -> ActivityLog:
        return log_activity(
            tenant=self.tenant,
            actor=self.user,
            action="recipe_updated",
            target_type="recipe",
            target_id=7,
        )

    def test_binnen_het_blok_niets_vastgelegd(self) -> None:
        voor = ActivityLog.objects.count()
        with geen_audit():
            entry = self._log()
        self.assertIsNone(entry.pk)
        self.assertEqual(entry.action, "recipe_updated")
        self.assertEqual(ActivityLog.objects.count(), voor)

    def test_na_het_blok_weer_vastgelegd(self) -> None:
        with geen_audit():
            pass
        self.assertIsNotNone(self._log().pk)

    def test_ook_na_een_fout_in_het_blok_weer_aan(self) -> None:
        with self.assertRaises(ValueError), geen_audit():
            raise ValueError("stuk")
        self.assertIsNotNone(self._log().pk)

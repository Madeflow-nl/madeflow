"""Tests for core.services.support_service (supportvraag-mails)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.core import mail
from django.test import override_settings
from django.utils import timezone

from alerts.models import Alert
from core.services.support_service import build_support_snapshot, send_support_question
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from payments.models import MolliePayout

# get_tenant_sentry_issues wordt hier gemockt; de query zelf is getest in
# core/tests_monitoring/test_sentry.py (waar de functie woont).
_GTSI = "core.services.monitoring.sentry.get_tenant_sentry_issues"
SUPPORT_EMAIL = "support@example.com"


@override_settings(PLATFORM_SUPPORT_EMAIL=SUPPORT_EMAIL)
class SendSupportQuestionServiceTests(MadeFlowTestCase):
    """Tests for send_support_question (service-vangnet + beide mails)."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.name = "Testbakkerij"
        self.tenant.save(update_fields=["name"])
        self.asker = User.objects.create_user(
            username="bakker",
            password="testpass123",
            first_name="Jan",
            email="jan@bakkerij.nl",
        )

    def test_sends_internal_and_confirmation(self) -> None:
        ok = send_support_question(
            tenant=self.tenant, user=self.asker, message="De kassa hangt.", page_path="/kassa/"
        )
        self.assertTrue(ok)
        self.assertEqual(len(mail.outbox), 2)
        internal, confirmation = mail.outbox
        self.assertEqual(internal.to, [SUPPORT_EMAIL])
        self.assertEqual(internal.reply_to, ["jan@bakkerij.nl"])
        self.assertIn("Testbakkerij", internal.subject)
        self.assertIn("De kassa hangt.", internal.body)
        self.assertIn("/kassa/", internal.body)
        self.assertEqual(confirmation.to, ["jan@bakkerij.nl"])
        self.assertEqual(confirmation.reply_to, [SUPPORT_EMAIL])
        self.assertIn("De kassa hangt.", confirmation.body)

    def test_user_without_email_gets_no_confirmation(self) -> None:
        user = User.objects.create_user(username="zonder", password="testpass123", email="")
        ok = send_support_question(tenant=self.tenant, user=user, message="vraag")
        self.assertTrue(ok)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [SUPPORT_EMAIL])
        self.assertIsNone(mail.outbox[0].reply_to or None)

    def test_confirmation_from_support_address(self) -> None:
        send_support_question(tenant=self.tenant, user=self.asker, message="vraag")
        self.assertEqual(mail.outbox[1].from_email, f"MadeFlow Support <{SUPPORT_EMAIL}>")

    @override_settings(PLATFORM_SUPPORT_EMAIL="")
    def test_zonder_supportadres_fail_closed(self) -> None:
        """Geen ontvanger ingesteld: niets versturen, False terug (de view meldt de fout)."""
        ok = send_support_question(tenant=self.tenant, user=self.asker, message="vraag")
        self.assertFalse(ok)
        self.assertEqual(len(mail.outbox), 0)

    def test_empty_message_fail_closed(self) -> None:
        ok = send_support_question(tenant=self.tenant, user=self.asker, message="   ")
        self.assertFalse(ok)
        self.assertEqual(len(mail.outbox), 0)

    def test_internal_mail_contains_snapshot_with_recent_activity(self) -> None:
        from core.services.activity_log import log_activity

        log_activity(
            tenant=self.tenant,
            actor=self.asker,
            action="settings_updated",
            target_type="tenant",
            target_id=self.tenant.pk,
            target_label="Testbakkerij",
            changes={"name": {"old": "A", "new": "B"}},
        )
        send_support_question(
            tenant=self.tenant, user=self.asker, message="vraag", page_path="/orders/"
        )
        body = mail.outbox[0].body
        self.assertIn("tenant_id=" + str(self.tenant.pk), body)
        self.assertIn("slug=" + self.tenant.slug, body)
        self.assertIn("/orders/", body)
        self.assertIn("Recente activiteit", body)
        self.assertIn("settings_updated", body)
        self.assertIn("bakker", body)  # actor-username in de logregel

    def test_snapshot_without_activity_shows_empty_marker(self) -> None:
        snapshot = build_support_snapshot(self.tenant, self.asker, "/x/")
        self.assertIn("(geen activiteit in dit venster)", snapshot)
        self.assertIn("Versie", snapshot)


class SupportSnapshotReconciliatieTests(TwoTenantTestCase):
    """De geld-aansluiting-sectie van het support-snapshot (COMMIT_9)."""

    def _onverklaard(self, *, sid: str, unexplained: str, tenant: Any = None) -> MolliePayout:
        return MolliePayout.objects.create(
            tenant=tenant or self.tenant,
            settlement_id=sid,
            status=MolliePayout.STATUS_PAIDOUT,
            net_amount=Decimal("100.00"),
            reconciliation_status=MolliePayout.RECON_ONVERKLAARD,
            unexplained_amount=Decimal(unexplained),
            settled_at=timezone.make_aware(datetime(2026, 6, 2, 12, 0)),
        )

    def test_onverklaarde_payout_in_snapshot(self) -> None:
        self._onverklaard(sid="stl1", unexplained="-12.50")
        snap = build_support_snapshot(self.tenant, self.user, "/orders/rapportage/uitbetalingen/")
        self.assertIn("Geld-aansluiting", snap)
        self.assertIn("Onverklaarde uitbetaling 02-06-2026", snap)
        self.assertIn("12,50", snap)

    def test_open_drift_alert_in_snapshot(self) -> None:
        Alert.objects.create(
            tenant=self.tenant,
            alert_type="accounting_drift_detected",
            title="3 boekingen wijken af van de boekhouding",
            message="x",
        )
        snap = build_support_snapshot(self.tenant, self.user, "")
        self.assertIn("Open melding", snap)
        self.assertIn("3 boekingen wijken af", snap)

    def test_no_section_when_all_clear(self) -> None:
        snap = build_support_snapshot(self.tenant, self.user, "")
        self.assertNotIn("Geld-aansluiting", snap)

    def test_dead_letter_in_snapshot(self) -> None:
        from notifications.models import FailedOutboundEmail

        FailedOutboundEmail.objects.create(
            tenant=self.tenant,
            mail_type="ready_for_pickup",
            recipient="klant@example.nl",
            context_ids={},
            idempotency_key="dl-snap",
            failure_reason="x",
        )
        snap = build_support_snapshot(self.tenant, self.user, "")
        self.assertIn("Niet-verzonden mail (queue)", snap)
        self.assertIn("1 mail open", snap)

    def test_dead_letter_tenant_isolation(self) -> None:
        from notifications.models import FailedOutboundEmail

        FailedOutboundEmail.objects.create(
            tenant=self.other_tenant,
            mail_type="ready_for_pickup",
            recipient="b@example.nl",
            context_ids={},
            idempotency_key="dl-other",
            failure_reason="x",
        )
        snap = build_support_snapshot(self.tenant, self.user, "")
        self.assertNotIn("Niet-verzonden mail (queue)", snap)

    def test_tenant_isolation(self) -> None:
        self._onverklaard(sid="stl_b", unexplained="-99.00", tenant=self.other_tenant)
        snap = build_support_snapshot(self.tenant, self.user, "")
        self.assertNotIn("Geld-aansluiting", snap)
        self.assertNotIn("99,00", snap)


class SupportSnapshotSentryTests(MadeFlowTestCase):
    """Het Sentry-blok in het snapshot: verschijnt, en faalt zacht (fail-open)."""

    @patch(
        _GTSI,
        return_value=[
            {"title": "RuntimeError in checkout", "count": 3, "last_seen": "2026-06-13T09:30:00Z"}
        ],
    )
    def test_snapshot_includes_sentry_block(self, _mock: MagicMock) -> None:
        snap = build_support_snapshot(self.tenant, self.user, "/kassa/")
        self.assertIn("Sentry-fouten", snap)
        self.assertIn("RuntimeError in checkout", snap)

    @patch(_GTSI, return_value=[])
    def test_snapshot_complete_without_sentry_when_empty(self, _mock: MagicMock) -> None:
        snap = build_support_snapshot(self.tenant, self.user, "/kassa/")
        self.assertNotIn("Sentry-fouten", snap)
        self.assertIn("Versie", snap)

    @patch(_GTSI, side_effect=RuntimeError("sentry down"))
    def test_snapshot_fail_open_on_exception(self, _mock: MagicMock) -> None:
        # Support-mail mag NOOIT breken op een Sentry-fout.
        snap = build_support_snapshot(self.tenant, self.user, "/kassa/")
        self.assertNotIn("Sentry-fouten", snap)
        self.assertIn("Versie", snap)

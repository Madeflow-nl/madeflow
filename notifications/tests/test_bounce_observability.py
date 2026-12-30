"""Observability-tests voor de bounce-retry (COMMIT_9).

Twee dingen: (1) ``schedule_bounce_retry`` schrijft een audit-log bij een
geplande en bij een uitgeputte retry; (2) de mail-digest telt over 7 dagen alleen
de sender-block-bounces (RBL), niet adres-ongeldig.
"""

from __future__ import annotations

from django.utils import timezone

from core.models import ActivityLog
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from notifications.bounce_classification import classify_bounce
from notifications.models import EmailDeliveryLog
from notifications.services.bounce_retry import schedule_bounce_retry
from notifications.services.mail_digest import build_mail_digest

HOME_NL_550 = "your IP 1.2.3.4 is in RBL ... spamcop ..."
RECIPIENT = "klant@example.com"


class RetryActivityLogTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.rbl = classify_bounce("550", HOME_NL_550, "permanent")
        self.now = timezone.now()

    def _schedule(self) -> None:
        schedule_bounce_retry(
            tenant=self.tenant,
            mail_type="order_confirmation",
            recipient=RECIPIENT,
            context_ids={"order_id": 42},
            classification=self.rbl,
            now=self.now,
        )

    def test_scheduled_retry_writes_activity_log(self) -> None:
        self._schedule()
        entry = ActivityLog.objects.filter(action="bounce_retry_scheduled").latest("id")
        self.assertEqual(entry.tenant_id, self.tenant.pk)
        self.assertIsNone(entry.actor)
        self.assertEqual(entry.target_type, "bounce_retry")

    def test_exhausted_retry_writes_activity_log(self) -> None:
        # order_confirmation = 2 pogingen; de 3e call put uit.
        self._schedule()
        self._schedule()
        self._schedule()
        self.assertTrue(ActivityLog.objects.filter(action="bounce_retry_exhausted").exists())


class DigestSenderBlockCounterTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        # De digest telt alleen LIVE-tenants (is_demo=False + eigen domein).
        self.tenant.domain = "testbakker.nl"
        self.tenant.is_demo = False
        self.tenant.save(update_fields=["domain", "is_demo"])

    def _make_fail(self, *, error_message: str, suffix: str) -> None:
        EmailDeliveryLog.objects.create(
            tenant=self.tenant,
            event_type=EmailDeliveryLog.EventType.PERMANENT_FAIL,
            recipient_email=RECIPIENT,
            sender_domain="mg.x.nl",
            email_type="order_confirmation",
            mailgun_event_id=f"evt-{suffix}",
            error_code="550",
            error_message=error_message,
            severity="permanent",
        )

    def test_counts_only_sender_block(self) -> None:
        self._make_fail(error_message=HOME_NL_550, suffix="rbl1")
        self._make_fail(error_message="listed in spamhaus blocklist", suffix="rbl2")
        # Adres-ongeldig telt NIET mee (vertekent het patroon).
        self._make_fail(error_message="mailbox does not exist; no such user", suffix="addr")

        data = build_mail_digest()
        self.assertEqual(data.sender_block_7d, 2)

    def test_zero_when_no_sender_block(self) -> None:
        self._make_fail(error_message="user unknown", suffix="addr-only")
        self.assertEqual(build_mail_digest().sender_block_7d, 0)

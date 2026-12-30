"""Model-tests voor de ``BounceRetry``-ledger (COMMIT_2).

Dekt de twee grendels die het fundament dragen: ``retry_key`` is uniek (de
get-or-create-sleutel voor de scheduler in COMMIT_4) en de rij is tenant-gescoopt
(een tweede tenant ziet de rij niet via ``for_tenant``).
"""

from __future__ import annotations

from django.db import IntegrityError, transaction

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from notifications.models import BounceRetry


class BounceRetryModelTests(MadeFlowTestCase):
    def test_retry_key_is_unique(self) -> None:
        BounceRetry.objects.create(
            tenant=self.tenant,
            mail_type="order_confirmation",
            recipient="klant@example.com",
            context_ids={"order_id": 42},
            retry_key=f"{self.tenant.pk}:order_confirmation:42",
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            BounceRetry.objects.create(
                tenant=self.tenant,
                mail_type="order_confirmation",
                recipient="klant@example.com",
                context_ids={"order_id": 42},
                retry_key=f"{self.tenant.pk}:order_confirmation:42",
            )

    def test_for_tenant_isolates_rows(self) -> None:
        other = Tenant.objects.create(
            name="Andere Bakker", slug="andere", domain="andere.nl", is_demo=False
        )
        mine = BounceRetry.objects.create(
            tenant=self.tenant,
            mail_type="order_reminder",
            recipient="a@example.com",
            context_ids={"account_id": 7},
            retry_key=f"{self.tenant.pk}:order_reminder:7",
        )
        theirs = BounceRetry.objects.create(
            tenant=other,
            mail_type="order_reminder",
            recipient="b@example.com",
            context_ids={"account_id": 9},
            retry_key=f"{other.pk}:order_reminder:9",
        )

        mine_qs = BounceRetry.objects.for_tenant(self.tenant)
        self.assertIn(mine, mine_qs)
        self.assertNotIn(theirs, mine_qs)

        their_qs = BounceRetry.objects.for_tenant(other)
        self.assertIn(theirs, their_qs)
        self.assertNotIn(mine, their_qs)

    def test_defaults(self) -> None:
        row = BounceRetry.objects.create(
            tenant=self.tenant,
            mail_type="order_confirmation",
            recipient="klant@example.com",
            retry_key=f"{self.tenant.pk}:order_confirmation:1",
        )
        self.assertEqual(row.status, BounceRetry.Status.SCHEDULED)
        self.assertEqual(row.attempts, 0)
        self.assertIsNone(row.next_attempt_at)
        self.assertEqual(row.context_ids, {})

"""Tests voor de bounce-retry beslislaag (COMMIT_4).

FrozenTimeMixin bevriest ``timezone.now()`` op wo 2026-05-06 12:00, zodat de
``next_attempt_at``-asserties deterministisch zijn. De selector wordt gevoed met
de letterlijke home.nl-550-string door ``classify_bounce`` (geen handmatig
geknutselde classificatie), zodat de test de echte productie-classifier dekt.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.utils import timezone

from accounts.models import CustomerAccount
from core.constants import ORDER_STATUS_COMPLETED, ORDER_STATUS_READY_PICKUP
from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from notifications.bounce_classification import BounceCategory, classify_bounce
from notifications.models import BounceRetry
from notifications.services.bounce_retry import (
    RETRY_SCHEDULE,
    build_retry_key,
    handle_bounce_for_retry,
    is_retryable,
    resolve_bounce_retry,
    resolve_subject,
    schedule_bounce_retry,
    should_still_send,
)
from orders.models import Order

# Letterlijke home.nl-550-bounce uit het prod-incident 2026-06-22.
HOME_NL_550 = "your IP 1.2.3.4 is in RBL ... spamcop ..."
# Echte adres-ongeldig-bounce (mailbox bestaat niet) -> mag NOOIT retrien.
ADDRESS_INVALID_550 = "550 5.1.1 user unknown; no such user here"


class IsRetryableTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.rbl = classify_bounce("550", HOME_NL_550, "permanent")
        # Sanity: de fixture is daadwerkelijk een sender-block.
        self.assertEqual(self.rbl.category, BounceCategory.VERZENDER_GEBLOKKEERD)

    def test_rbl_order_confirmation_is_retryable(self) -> None:
        self.assertTrue(is_retryable(self.rbl, "order_confirmation", {"order_id": 42}))

    def test_rbl_order_reminder_is_retryable(self) -> None:
        self.assertTrue(is_retryable(self.rbl, "order_reminder", {"account_id": 7}))

    def test_address_invalid_never_retryable(self) -> None:
        bad = classify_bounce("550", ADDRESS_INVALID_550, "permanent")
        self.assertEqual(bad.category, BounceCategory.ADRES_ONGELDIG)
        self.assertFalse(is_retryable(bad, "order_confirmation", {"order_id": 42}))

    def test_unknown_category_never_retryable(self) -> None:
        unknown = classify_bounce("999", "iets onverklaarbaars", "permanent")
        self.assertEqual(unknown.category, BounceCategory.ONBEKEND)
        self.assertFalse(is_retryable(unknown, "order_confirmation", {"order_id": 42}))

    def test_unknown_mail_type_never_retryable(self) -> None:
        # Niet in het schema -> buiten scope, geen retry. (ready_for_pickup stond
        # hier tot 27 aug 2026; dat type hoort nu juist wel in het schema.)
        self.assertFalse(is_retryable(self.rbl, "review_rating", {"order_id": 42}))

    def test_missing_subject_id_never_retryable(self) -> None:
        self.assertFalse(is_retryable(self.rbl, "order_confirmation", {}))
        self.assertFalse(is_retryable(self.rbl, "order_reminder", {"order_id": 42}))


class ScheduleBounceRetryTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.rbl = classify_bounce("550", HOME_NL_550, "permanent")
        self.now = timezone.now()

    def _schedule(self, mail_type: str, context_ids: dict[str, int]) -> BounceRetry | None:
        return schedule_bounce_retry(
            tenant=self.tenant,
            mail_type=mail_type,
            recipient="klant@example.com",
            context_ids=context_ids,
            classification=self.rbl,
            now=self.now,
        )

    def test_order_confirmation_schedule_and_cap(self) -> None:
        ctx = {"order_id": 42}

        first = self._schedule("order_confirmation", ctx)
        assert first is not None
        self.assertEqual(first.status, BounceRetry.Status.SCHEDULED)
        self.assertEqual(first.attempts, 1)
        self.assertEqual(first.next_attempt_at, self.now + timedelta(minutes=60))

        second = self._schedule("order_confirmation", ctx)
        assert second is not None
        self.assertEqual(second.pk, first.pk)  # zelfde ledgerrij (retry_key)
        self.assertEqual(second.attempts, 2)
        self.assertEqual(second.next_attempt_at, self.now + timedelta(minutes=240))

        third = self._schedule("order_confirmation", ctx)
        assert third is not None
        self.assertEqual(third.status, BounceRetry.Status.EXHAUSTED)
        self.assertEqual(third.attempts, 2)
        self.assertIsNone(third.next_attempt_at)

        # Eén logische mail -> precies één ledgerrij.
        self.assertEqual(BounceRetry.objects.count(), 1)

    def test_order_reminder_schedule(self) -> None:
        ctx = {"account_id": 7}
        expected = RETRY_SCHEDULE["order_reminder"]  # [30, 120, 360]

        for index, minutes in enumerate(expected):
            row = self._schedule("order_reminder", ctx)
            assert row is not None
            self.assertEqual(row.attempts, index + 1)
            self.assertEqual(row.status, BounceRetry.Status.SCHEDULED)
            self.assertEqual(row.next_attempt_at, self.now + timedelta(minutes=minutes))

        exhausted = self._schedule("order_reminder", ctx)
        assert exhausted is not None
        self.assertEqual(exhausted.status, BounceRetry.Status.EXHAUSTED)
        self.assertIsNone(exhausted.next_attempt_at)

    def test_retry_key_is_tenant_scoped(self) -> None:
        row = self._schedule("order_reminder", {"account_id": 7})
        assert row is not None
        self.assertEqual(row.retry_key, f"{self.tenant.pk}:order_reminder:7")

    def test_address_invalid_is_not_scheduled(self) -> None:
        bad = classify_bounce("550", ADDRESS_INVALID_550, "permanent")
        result = schedule_bounce_retry(
            tenant=self.tenant,
            mail_type="order_confirmation",
            recipient="klant@example.com",
            context_ids={"order_id": 42},
            classification=bad,
            now=self.now,
        )
        self.assertIsNone(result)
        self.assertEqual(BounceRetry.objects.count(), 0)

    def test_unknown_mail_type_is_not_scheduled(self) -> None:
        result = self._schedule("review_rating", {"order_id": 42})
        self.assertIsNone(result)
        self.assertEqual(BounceRetry.objects.count(), 0)


RECIPIENT = "klant@example.com"


class ResolveSubjectTests(MadeFlowTestCase):
    """De subject-resolver: order_id direct, reminder via uniek account, fail-closed."""

    def _make_account(
        self, *, tenant: Tenant, user_email: str, customer_email: str
    ) -> CustomerAccount:
        user = User.objects.create_user(username=f"u-{user_email}", email=user_email, password="x")
        from customers.models import Customer
        from products.models import PriceCategory

        pc = PriceCategory.objects.filter(tenant=tenant).first() or PriceCategory.objects.create(
            tenant=tenant, name="Retail", slug=f"retail-{tenant.pk}", is_default=True
        )
        customer = Customer.objects.create(
            tenant=tenant, name="Klant", email=customer_email, price_category=pc
        )
        return CustomerAccount.objects.create(
            user=user, customer=customer, tenant=tenant, is_active=True
        )

    def test_order_id_wins_directly(self) -> None:
        self.assertEqual(
            resolve_subject(self.tenant, "order_confirmation", 42, RECIPIENT),
            {"order_id": 42},
        )

    def test_reminder_resolves_single_account_via_user_email(self) -> None:
        account = self._make_account(
            tenant=self.tenant, user_email=RECIPIENT, customer_email="ander@x.nl"
        )
        self.assertEqual(
            resolve_subject(self.tenant, "order_reminder", None, RECIPIENT),
            {"account_id": account.pk},
        )

    def test_reminder_no_account_fails_closed(self) -> None:
        self.assertIsNone(resolve_subject(self.tenant, "order_reminder", None, RECIPIENT))

    def test_reminder_ambiguous_accounts_fail_closed(self) -> None:
        # Twee accounts matchen hetzelfde adres (één via user-, één via customer-email).
        self._make_account(tenant=self.tenant, user_email=RECIPIENT, customer_email="a@x.nl")
        self._make_account(tenant=self.tenant, user_email="b@x.nl", customer_email=RECIPIENT)
        self.assertIsNone(resolve_subject(self.tenant, "order_reminder", None, RECIPIENT))

    def test_reminder_lookup_is_tenant_scoped(self) -> None:
        other = Tenant.objects.create(
            name="Andere", slug="andere", domain="andere.nl", is_demo=False
        )
        self._make_account(tenant=other, user_email=RECIPIENT, customer_email="x@x.nl")
        # Account bestaat alleen in de andere tenant -> onze tenant ziet niets.
        self.assertIsNone(resolve_subject(self.tenant, "order_reminder", None, RECIPIENT))


class HandleBounceForRetryTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.rbl = classify_bounce("550", HOME_NL_550, "permanent")
        self.now = timezone.now()

    def test_rbl_order_confirmation_schedules(self) -> None:
        row = handle_bounce_for_retry(
            tenant=self.tenant,
            mail_type="order_confirmation",
            order_id=42,
            recipient=RECIPIENT,
            classification=self.rbl,
            now=self.now,
        )
        assert row is not None
        self.assertEqual(row.status, BounceRetry.Status.SCHEDULED)
        self.assertEqual(row.context_ids, {"order_id": 42})

    def test_address_invalid_does_not_schedule(self) -> None:
        bad = classify_bounce("550", ADDRESS_INVALID_550, "permanent")
        row = handle_bounce_for_retry(
            tenant=self.tenant,
            mail_type="order_confirmation",
            order_id=42,
            recipient=RECIPIENT,
            classification=bad,
            now=self.now,
        )
        self.assertIsNone(row)
        self.assertEqual(BounceRetry.objects.count(), 0)

    def test_non_schedule_mail_type_does_not_schedule(self) -> None:
        row = handle_bounce_for_retry(
            tenant=self.tenant,
            mail_type="review_rating",
            order_id=42,
            recipient=RECIPIENT,
            classification=self.rbl,
            now=self.now,
        )
        self.assertIsNone(row)
        self.assertEqual(BounceRetry.objects.count(), 0)


class ResolveBounceRetryTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.rbl = classify_bounce("550", HOME_NL_550, "permanent")
        row = schedule_bounce_retry(
            tenant=self.tenant,
            mail_type="order_confirmation",
            recipient=RECIPIENT,
            context_ids={"order_id": 42},
            classification=self.rbl,
            now=timezone.now(),
        )
        assert row is not None
        self.row = row

    def test_delivered_resolves_scheduled_row(self) -> None:
        resolved = resolve_bounce_retry(
            tenant=self.tenant, mail_type="order_confirmation", order_id=42, recipient=RECIPIENT
        )
        self.assertTrue(resolved)
        self.row.refresh_from_db()
        self.assertEqual(self.row.status, BounceRetry.Status.RESOLVED)
        self.assertIsNone(self.row.next_attempt_at)

    def test_resolve_is_idempotent(self) -> None:
        self.assertTrue(
            resolve_bounce_retry(
                tenant=self.tenant, mail_type="order_confirmation", order_id=42, recipient=RECIPIENT
            )
        )
        # Tweede delivered-event raakt 0 rijen (al resolved).
        self.assertFalse(
            resolve_bounce_retry(
                tenant=self.tenant, mail_type="order_confirmation", order_id=42, recipient=RECIPIENT
            )
        )

    def test_resolve_skips_non_schedule_mail_type(self) -> None:
        self.assertFalse(
            resolve_bounce_retry(
                tenant=self.tenant, mail_type="review_rating", order_id=42, recipient=RECIPIENT
            )
        )


class BuildRetryKeyTests(MadeFlowTestCase):
    def _row(self, *, attempts: int, context_ids: dict[str, int]) -> BounceRetry:
        return BounceRetry.objects.create(
            tenant=self.tenant,
            mail_type="order_confirmation",
            recipient=RECIPIENT,
            context_ids=context_ids,
            retry_key=f"{self.tenant.pk}:order_confirmation:{context_ids.get('order_id', 'x')}",
            attempts=attempts,
        )

    def test_key_has_attempt_suffix(self) -> None:
        row = self._row(attempts=1, context_ids={"order_id": 42})
        self.assertEqual(build_retry_key(row), "order_confirmation:42:retry1")

    def test_key_changes_per_attempt(self) -> None:
        row = self._row(attempts=2, context_ids={"order_id": 42})
        self.assertEqual(build_retry_key(row), "order_confirmation:42:retry2")

    def test_unresolvable_subject_returns_none(self) -> None:
        row = self._row(attempts=1, context_ids={})
        self.assertIsNone(build_retry_key(row))


class ShouldStillSendTests(MadeFlowTestCase):
    def _row(self, context_ids: dict[str, int]) -> BounceRetry:
        return BounceRetry.objects.create(
            tenant=self.tenant,
            mail_type="order_confirmation",
            recipient=RECIPIENT,
            context_ids=context_ids,
            retry_key=f"{self.tenant.pk}:order_confirmation:{context_ids.get('order_id', 'x')}",
            attempts=1,
        )

    def test_clean_row_should_send(self) -> None:
        self.assertTrue(should_still_send(self._row({"order_id": 42})))

    def test_already_delivered_should_not_send(self) -> None:
        from notifications.models import EmailDeliveryLog

        EmailDeliveryLog.objects.create(
            tenant=self.tenant,
            event_type=EmailDeliveryLog.EventType.DELIVERED,
            recipient_email=RECIPIENT,
            sender_domain="mg.x.nl",
            email_type="order_confirmation",
            order_id=42,
            mailgun_event_id="deliv-guard-1",
        )
        self.assertFalse(should_still_send(self._row({"order_id": 42})))

    def test_terminal_order_should_not_send(self) -> None:
        from decimal import Decimal

        from orders.models import Order

        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("10.00"),
            status="cancelled",
            fulfilment_type="pickup",
        )
        self.assertFalse(should_still_send(self._row({"order_id": order.pk})))

    def test_delivered_lookup_is_tenant_scoped(self) -> None:
        from notifications.models import EmailDeliveryLog

        other = Tenant.objects.create(
            name="Andere", slug="andere", domain="andere.nl", is_demo=False
        )
        # Delivered-log in een ándere tenant mag deze retry niet onderdrukken.
        EmailDeliveryLog.objects.create(
            tenant=other,
            event_type=EmailDeliveryLog.EventType.DELIVERED,
            recipient_email=RECIPIENT,
            sender_domain="mg.x.nl",
            email_type="order_confirmation",
            order_id=42,
            mailgun_event_id="deliv-guard-other",
        )
        self.assertTrue(should_still_send(self._row({"order_id": 42})))


class ReadyForPickupRetryTests(MadeFlowTestCase):
    """De afhaalmelding hoort in het retry-schema, maar niet na het ophalen.

    Aanleiding: KRS-2026-1370, 27 aug 2026. De afhaalmelding bouncete op een
    blacklist-blokkade aan onze verzendkant en werd nooit opnieuw geprobeerd,
    omdat dit mailtype als enige urgente mail buiten het schema stond. De klant
    stond op "klaar" en wist het niet.
    """

    def setUp(self) -> None:
        super().setUp()
        self.rbl = classify_bounce(
            "SoftBounce",
            "Unable to temporarily deliver message.",
            "temporary",
            "smtp; 554 5.7.1 blocked using bl.spamcop.net",
        )

    def test_afhaalmelding_is_nu_retryable(self) -> None:
        self.assertEqual(self.rbl.category, BounceCategory.VERZENDER_GEBLOKKEERD)
        self.assertTrue(is_retryable(self.rbl, "ready_for_pickup", {"order_id": 42}))

    def test_afhaalmelding_gebruikt_het_zelfde_dag_schema(self) -> None:
        self.assertEqual(RETRY_SCHEDULE["ready_for_pickup"], [30, 120, 360])

    def _row(self, status: str) -> BounceRetry:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now().date(),
            status=status,
            total=Decimal("10.00"),
        )
        return BounceRetry.objects.create(
            tenant=self.tenant,
            mail_type="ready_for_pickup",
            recipient=RECIPIENT,
            context_ids={"order_id": order.pk},
            retry_key=f"{self.tenant.pk}:ready_for_pickup:{order.pk}",
            attempts=1,
        )

    def test_niet_opnieuw_sturen_als_de_klant_hem_al_heeft_opgehaald(self) -> None:
        # Tussen de bounce en de volgende poging zitten uren; in die tijd komt
        # de klant gewoon langs. Dan is "je bestelling ligt klaar" verwarrend.
        self.assertFalse(should_still_send(self._row(ORDER_STATUS_COMPLETED)))

    def test_wel_opnieuw_sturen_zolang_de_bestelling_klaarstaat(self) -> None:
        self.assertTrue(should_still_send(self._row(ORDER_STATUS_READY_PICKUP)))

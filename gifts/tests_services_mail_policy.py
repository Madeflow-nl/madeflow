"""Mailbeleid voor cadeauorders: welke routinemail wegvalt (specs 34-36).

Een vaste lijst per mailtype op de opgeslagen binding, tenantgebonden. Elk ander
type gaat door zonder query.
"""

from __future__ import annotations

from django.utils import timezone

from gifts.services.mail_policy import (
    GIFT_SUPPRESSED_MAIL_TYPES,
    gift_suppresses_mail,
    order_gets_mail,
)
from gifts.tests_services_order_mail_context import GiftOrderMailBase
from orders.models import Order

ROUTINE = ("baking_reminder", "review_google", "review_rating")
KEPT = (
    "ready_for_pickup",
    "order_confirmation",
    "order_confirmation_on_account",
    "order_modified",
    "order_cancelled",
    "pickup_date_changed",
    "pickup_location_changed",
    "payment_failed",
    "payment_reminder",
    "checkout_reminder",
    "invoice_send",
    "invoice_reminder",
    "gift_forward",
)


class GiftMailPolicyTests(GiftOrderMailBase):
    def plain_order(self) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=self.order.total,
        )

    def test_exactly_the_three_routine_mails_fall_away_ready_mail_stays(self) -> None:
        self.assertEqual(GIFT_SUPPRESSED_MAIL_TYPES, frozenset(ROUTINE))
        for mail_type in ROUTINE:
            self.assertTrue(gift_suppresses_mail(self.tenant.pk, self.order.pk, mail_type))
            self.assertFalse(order_gets_mail(self.order, mail_type))

    def test_necessary_and_requested_mails_keep_going_without_query(self) -> None:
        for mail_type in KEPT:
            with self.assertNumQueries(0):
                self.assertTrue(order_gets_mail(self.order, mail_type))

    def test_other_order_of_the_same_customer_keeps_routine_mails(self) -> None:
        plain = self.plain_order()
        for mail_type in ROUTINE:
            with self.assertNumQueries(1):
                self.assertTrue(order_gets_mail(plain, mail_type))

    def test_binding_is_read_per_tenant(self) -> None:
        self.assertFalse(
            gift_suppresses_mail(self.other_tenant.pk, self.order.pk, "baking_reminder")
        )

    def test_unsaved_order_is_not_a_gift_order(self) -> None:
        unsaved = Order(tenant=self.tenant, customer=self.customer)
        with self.assertNumQueries(0):
            self.assertTrue(order_gets_mail(unsaved, "ready_for_pickup"))

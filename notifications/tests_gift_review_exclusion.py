"""Een cadeauorder krijgt geen reviewmail; een gewone order nog wel.

Cadeauorders krijgen twee dagen na het ophalen de doorgeefmail
(gifts/services/forward_mail.py). Laag 1: de selectie in send_review_requests.
Laag 2: send_review_google/send_review_rating weigeren een cadeauorder ook
bij een directe aanroep. Alle mail is lokale capture.
"""

from __future__ import annotations

from datetime import timedelta
from io import StringIO

from django.core import mail
from django.core.management import call_command
from django.utils import timezone

from branding.models import BrandKit
from customers.models import Customer
from gifts.tests_services_order_mail_context import GiftOrderMailBase
from notifications.management.commands.send_review_requests import Command
from notifications.services.preferences import send_review_google, send_review_rating
from orders.models import Order


class GiftOrderReviewExclusionTests(GiftOrderMailBase):
    def setUp(self) -> None:
        super().setUp()
        BrandKit.load(self.tenant)
        self.tenant.google_place_id = "ChIJ_test_place_id"
        self.tenant.save(update_fields=["google_place_id"])
        self.customer.email = "sam@example.com"
        self.customer.save(update_fields=["email"])
        picked_up = timezone.localdate() - timedelta(days=3)
        Order.objects.filter(pk=self.order.pk).update(status="completed", pickup_date=picked_up)
        other = Customer.objects.create(tenant=self.tenant, name="Jan", email="jan@example.com")
        self.plain = Order.objects.create(
            tenant=self.tenant,
            customer=other,
            status="completed",
            order_date=timezone.now(),
            pickup_date=picked_up,
            total=self.order.total,
        )

    def test_command_mails_plain_order_but_not_the_gift_order(self) -> None:
        call_command("send_review_requests", stdout=StringIO())
        self.assertEqual([m.to for m in mail.outbox], [["jan@example.com"]])
        self.plain.refresh_from_db()
        self.assertIsNotNone(self.plain.review_request_sent_at)
        gift_order = Order.objects.get(pk=self.order.pk)
        self.assertIsNone(gift_order.review_request_sent_at)

    def test_selection_layer_leaves_out_the_gift_order(self) -> None:
        eligible = Command()._get_eligible_orders(timezone.localdate(), self.tenant)
        self.assertEqual(list(eligible), [self.plain])

    def test_direct_service_calls_refuse_the_gift_order(self) -> None:
        gift_order = Order.objects.select_related("tenant", "customer").get(pk=self.order.pk)
        self.assertFalse(send_review_google(gift_order))
        self.assertFalse(send_review_rating(gift_order))
        self.assertEqual(len(mail.outbox), 0)

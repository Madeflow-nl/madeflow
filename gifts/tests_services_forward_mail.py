"""Doorgeefmail twee dagen na het ophalen van een cadeaubroodje (besluit sep 2026).

Bewijst selectie en timing (dag 1 niets, dag 2 precies één, tweede run niets),
de uitsluitingen (geannuleerd, al doorgegeven, afgemeld, vrijgave dicht,
campagne uit, split parent, andere tenant), de hercontrole vlak vóór de
provider en de inhoud. Alle mail is lokale capture.
"""

from __future__ import annotations

from datetime import timedelta
from io import StringIO
from unittest.mock import MagicMock, patch
from urllib.parse import unquote

import fakeredis
from django.core import mail
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone

from branding.models import BrandKit
from customers.models import NewsletterConsent
from gifts.models import GiftCampaign, GiftDelivery, GiftGrant
from gifts.services.credentials import InvalidGiftCredential, load_gift_token
from gifts.services.forward_mail import (
    forward_block_reason,
    forward_candidates,
    forward_delivery_key,
    gift_forward_guard,
    render_forward_mail,
    schedule_forward_mail,
)
from gifts.tests_services_order_mail_context import GiftOrderMailBase
from notifications.email_queue.tasks import send_email_task
from notifications.exceptions import MailPermanent
from orders.models import Order

FORBIDDEN_COPY = (
    "Extra producten blijven betaald",
    "Jouw broodje blijft van jou",
    "\u2014",
    "\u2013",
)


class ForwardMailBase(GiftOrderMailBase):
    def setUp(self) -> None:
        super().setUp()
        BrandKit.load(self.tenant)
        self.picked_up(days_ago=2)

    def picked_up(self, *, days_ago: int, status: str = "completed") -> None:
        Order.objects.filter(pk=self.order.pk).update(
            status=status, pickup_date=timezone.localdate() - timedelta(days=days_ago)
        )

    def run_cron(self) -> MagicMock:
        with (
            patch("gifts.services.forward_mail.enqueue") as enqueue,
            self.captureOnCommitCallbacks(execute=True),
        ):
            call_command("send_gift_forward_mails", stdout=StringIO())
        return enqueue

    def forward_deliveries(self) -> int:
        return GiftDelivery.objects.filter(
            tenant=self.tenant, delivery_key__startswith="gift:forward:"
        ).count()

    def assert_nothing_planned(self) -> None:
        self.run_cron().assert_not_called()
        self.assertEqual(self.forward_deliveries(), 0)


class ForwardMailSelectionTests(ForwardMailBase):
    def test_day_one_nothing_day_two_exactly_one_second_run_nothing(self) -> None:
        self.picked_up(days_ago=1)
        self.assert_nothing_planned()

        self.picked_up(days_ago=2)
        enqueue = self.run_cron()
        enqueue.assert_called_once()
        kwargs = enqueue.call_args.kwargs
        self.assertEqual(kwargs["mail_type"], "gift_forward")
        self.assertEqual(kwargs["recipient"], self.grant.email)
        self.assertEqual(kwargs["idempotency_key"], forward_delivery_key(self.grant.pk))
        self.assertEqual(set(kwargs["context_ids"]), {"delivery_id"})
        self.assertNotIn(self.grant.code, str(enqueue.call_args))

        self.run_cron().assert_not_called()
        self.assertEqual(self.forward_deliveries(), 1)

    def test_ready_statuses_qualify_and_open_or_cancelled_orders_never(self) -> None:
        for status in ("ready_pickup", "ready_shipping"):
            self.picked_up(days_ago=3, status=status)
            self.assertEqual(
                list(forward_candidates(self.tenant, timezone.localdate())), [self.grant]
            )
        for status in ("cancelled", "pending", "processing"):
            self.picked_up(days_ago=3, status=status)
            self.assertFalse(forward_candidates(self.tenant, timezone.localdate()).exists())
            self.assertFalse(
                schedule_forward_mail(self.tenant, self.grant.pk, today=timezone.localdate())
            )
        self.assertEqual(self.forward_deliveries(), 0)

    def test_already_shared_gets_nothing(self) -> None:
        self.give_away()
        self.assert_nothing_planned()

    def test_unsubscribed_owner_gets_nothing(self) -> None:
        NewsletterConsent.objects.create(
            tenant=self.tenant,
            email=self.grant.email,
            status=NewsletterConsent.Status.UNSUBSCRIBED,
            unsubscribed_at=timezone.now(),
        )
        self.assert_nothing_planned()

    def test_closed_route_gets_nothing_and_leaves_no_marker(self) -> None:
        with override_settings(GIFT_SHARE_BLOCK_ROUTES={}):
            self.assert_nothing_planned()
        self.run_cron().assert_called_once()

    def test_inactive_or_ended_campaign_gets_nothing(self) -> None:
        GiftCampaign.objects.filter(pk=self.grant.campaign_id).update(is_active=False)
        self.assert_nothing_planned()
        campaign = GiftCampaign.objects.get(pk=self.grant.campaign_id)
        GiftCampaign.objects.filter(pk=campaign.pk).update(is_active=True)
        with patch("django.utils.timezone.now", return_value=campaign.ends_at):
            self.assert_nothing_planned()

    def test_split_parent_gets_nothing(self) -> None:
        Order.objects.filter(pk=self.order.pk).update(is_split_parent=True)
        self.assert_nothing_planned()

    def test_plain_orders_and_other_tenant_get_nothing(self) -> None:
        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            order_date=timezone.now(),
            pickup_date=timezone.localdate() - timedelta(days=5),
            total=self.order.total,
        )
        today = timezone.localdate()
        self.assertEqual(list(forward_candidates(self.tenant, today)), [self.grant])
        self.assertFalse(forward_candidates(self.other_tenant, today).exists())
        self.assertFalse(schedule_forward_mail(self.other_tenant, self.grant.pk, today=today))

    def test_dry_run_plans_nothing(self) -> None:
        out = StringIO()
        with patch("gifts.services.forward_mail.enqueue") as enqueue:
            call_command("send_gift_forward_mails", "--dry-run", stdout=out)
        enqueue.assert_not_called()
        self.assertIn(f"cadeaurecht {self.grant.pk}", out.getvalue())
        self.assertEqual(self.forward_deliveries(), 0)


class ForwardMailSendBase(ForwardMailBase):
    def setUp(self) -> None:
        super().setUp()
        self.enterContext(
            patch("notifications.email_queue.tasks.get_redis", return_value=fakeredis.FakeRedis())
        )
        self.enterContext(
            patch("notifications.email_queue.tasks.acquire_rate_token", return_value=(True, 0.0))
        )
        self.assertTrue(
            schedule_forward_mail(self.tenant, self.grant.pk, today=timezone.localdate())
        )
        self.delivery = GiftDelivery.objects.get(
            tenant=self.tenant, delivery_key=forward_delivery_key(self.grant.pk)
        )

    def send(self, key: str = "first") -> None:
        send_email_task(
            tenant_id=self.tenant.pk,
            mail_type="gift_forward",
            recipient=self.grant.email,
            context_ids={"delivery_id": self.delivery.pk},
            idempotency_key=f"{forward_delivery_key(self.grant.pk)}:{key}",
        )


class ForwardMailSendTests(ForwardMailSendBase):
    def test_sends_once_with_share_link_and_marks_sent(self) -> None:
        self.send("first")
        self.send("after-redis-expiry")
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        html = str(message.alternatives[0][0])  # type: ignore[union-attr]
        self.assertEqual(message.subject, "Een klein gebaar kan verder rijzen")
        for body in (html, message.body):
            self.assertIn("Een klein gebaar kan verder rijzen", body)
            self.assertIn("Geef een broodje door", body)
            self.assertIn("/cadeau/doorgeven/", body)
            self.assertNotIn(self.grant.code, body)
            for wrong in FORBIDDEN_COPY:
                self.assertNotIn(wrong, body)
        self.assertIn("broodje-gouden-strik.webp", html)
        self.delivery.refresh_from_db()
        self.assertIsNotNone(self.delivery.sent_at)

    def test_shared_after_planning_sends_nothing(self) -> None:
        self.give_away()
        with self.assertRaises(MailPermanent):
            self.send()
        self.assertEqual(len(mail.outbox), 0)

    def test_cancelled_after_planning_sends_nothing(self) -> None:
        Order.objects.filter(pk=self.order.pk).update(status="cancelled")
        with self.assertRaises(MailPermanent):
            self.send()
        self.assertEqual(len(mail.outbox), 0)
        self.delivery.refresh_from_db()
        self.assertIsNone(self.delivery.sent_at)

    def test_initial_gift_renderer_refuses_a_forward_delivery(self) -> None:
        with self.assertRaises(MailPermanent):
            send_email_task(
                tenant_id=self.tenant.pk,
                mail_type="gift_signup",
                recipient=self.grant.email,
                context_ids={"delivery_id": self.delivery.pk},
                idempotency_key="wrong-type",
            )
        self.assertEqual(len(mail.outbox), 0)


class ForwardMailRenderTests(ForwardMailSendBase):
    def test_share_token_is_purpose_bound_to_this_grant(self) -> None:
        content = render_forward_mail(self.tenant, self.delivery.pk)
        start = content.plain.index("/cadeau/doorgeven/") + len("/cadeau/doorgeven/")
        token = unquote(content.plain[start:].split("/", 1)[0])
        self.assertEqual(load_gift_token(self.tenant, token, purpose="share").pk, self.grant.pk)
        with self.assertRaises(InvalidGiftCredential):
            load_gift_token(self.tenant, token, purpose="checkout")
        self.assertNotIn("Afmelden", content.plain)

    def test_broadcast_route_adds_unsubscribe_link_and_stream(self) -> None:
        self.use_routes("broadcast")
        content = render_forward_mail(self.tenant, self.delivery.pk)
        self.assertIn("Afmelden", content.plain)
        self.send()
        message = mail.outbox[0]
        self.assertEqual(getattr(message, "esp_extra", {}), {"MessageStream": "gift-test"})
        self.assertIn("List-Unsubscribe", message.extra_headers)

    def test_other_tenant_or_unknown_delivery_renders_nothing(self) -> None:
        with self.assertRaises(InvalidGiftCredential):
            render_forward_mail(self.other_tenant, self.delivery.pk)
        initial = GiftDelivery.objects.create(
            tenant=self.tenant, grant=self.grant, delivery_key="gift:initial:x"
        )
        with self.assertRaises(InvalidGiftCredential):
            render_forward_mail(self.tenant, initial.pk)


class ForwardBlockReasonTests(ForwardMailBase):
    def reason(self) -> str:
        grant = GiftGrant.objects.select_related("tenant", "campaign", "order").get(
            pk=self.grant.pk
        )
        return forward_block_reason(grant, timezone.localdate())

    def test_reasons_are_fail_closed_and_empty_only_when_all_holds(self) -> None:
        self.assertEqual(self.reason(), "")
        self.picked_up(days_ago=1)
        self.assertEqual(self.reason(), "order niet (lang genoeg) opgehaald")
        self.picked_up(days_ago=2, status="cancelled")
        self.assertEqual(self.reason(), "order niet (lang genoeg) opgehaald")
        self.picked_up(days_ago=2)
        with override_settings(GIFT_SHARE_BLOCK_ROUTES={}):
            self.assertEqual(self.reason(), "geen vrijgave")
        self.give_away()
        self.assertEqual(self.reason(), "al doorgegeven")


class ForwardGuardTests(ForwardMailSendBase):
    def test_guard_yields_route_then_nothing_once_sent(self) -> None:
        context_ids = {"delivery_id": self.delivery.pk}
        with gift_forward_guard(self.tenant.pk, context_ids, self.grant.email) as route:
            self.assertEqual(route["classification"], "transactional")  # type: ignore[index]
        with gift_forward_guard(self.tenant.pk, context_ids, self.grant.email) as route:
            self.assertIsNone(route)

    def test_guard_refuses_other_recipient_tenant_or_initial_delivery(self) -> None:
        context_ids = {"delivery_id": self.delivery.pk}
        with self.assertRaises(MailPermanent):
            with gift_forward_guard(self.tenant.pk, context_ids, "iemand@example.com"):
                pass
        with self.assertRaises(MailPermanent):
            with gift_forward_guard(self.other_tenant.pk, context_ids, self.grant.email):
                pass
        initial = GiftDelivery.objects.create(
            tenant=self.tenant, grant=self.grant, delivery_key="gift:initial:y"
        )
        with self.assertRaises(MailPermanent):
            with gift_forward_guard(self.tenant.pk, {"delivery_id": initial.pk}, self.grant.email):
                pass

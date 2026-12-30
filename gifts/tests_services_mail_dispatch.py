from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

import fakeredis
from django.core import mail
from django.db import transaction
from django.test import override_settings
from django.utils import timezone

from branding.models import BrandKit
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from customers.models import NewsletterConsent
from gifts.models import GiftCampaign, GiftDelivery
from gifts.services.credentials import make_gift_token
from gifts.services.issuance import issue_signup_gift
from gifts.services.mail_dispatch import gift_delivery_guard, gift_mail_type, schedule_gift_mail
from gifts.services.referral import give_gift
from gifts.services.signup import GiftSignupResult
from gifts.tests_services_referral import route_config
from notifications.email_queue.tasks import send_email_task
from notifications.exceptions import MailPermanent
from products.models import Product


class _GiftDispatchBase(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        BrandKit.load(self.tenant)
        product = Product.objects.create(tenant=self.tenant, name="Brood")
        campaign = GiftCampaign.objects.create(
            tenant=self.tenant,
            product=product,
            slug="gift",
            name="Cadeau",
            is_active=True,
            issuance_limit=10,
            starts_at=timezone.now(),
            ends_at=timezone.now() + timedelta(days=10),
        )
        self.grant, _ = issue_signup_gift(self.tenant, campaign.pk, "anne@example.com")
        self.intent = GiftSignupResult(self.grant.pk, "signup", f"gift:initial:{self.grant.pk}")
        # De cadeaumail gaat pas na een bevestigde aanmelding (sep 2026).
        self.consent = NewsletterConsent.objects.create(
            tenant=self.tenant,
            email=self.grant.email,
            status=NewsletterConsent.Status.CONFIRMED,
            source="gift_mail_click",
            text_version="hlw-gift-v1",
            requested_at=timezone.now(),
            confirmed_at=timezone.now(),
        )
        self.enterContext(
            patch("notifications.email_queue.tasks.get_redis", return_value=fakeredis.FakeRedis())
        )
        self.enterContext(
            patch("notifications.email_queue.tasks.acquire_rate_token", return_value=(True, 0.0))
        )


class GiftMailDispatchTests(_GiftDispatchBase):
    def test_enqueue_only_after_commit_with_ids_and_duplicate_does_not_enqueue(self) -> None:
        with patch("gifts.services.mail_dispatch.enqueue") as enqueue:
            with self.captureOnCommitCallbacks(execute=True):
                schedule_gift_mail(self.tenant, self.intent)
                schedule_gift_mail(self.tenant, self.intent)
                enqueue.assert_not_called()
            enqueue.assert_called_once()
            context = enqueue.call_args.kwargs["context_ids"]
            self.assertEqual(set(context), {"delivery_id"})
            self.assertIs(type(context["delivery_id"]), int)
            self.assertNotIn(self.grant.code, str(enqueue.call_args))

    def test_rollback_discards_queue_callback_and_delivery(self) -> None:
        with patch("gifts.services.mail_dispatch.enqueue") as enqueue:
            with self.captureOnCommitCallbacks(execute=True):
                with self.assertRaises(RuntimeError), transaction.atomic():
                    schedule_gift_mail(self.tenant, self.intent)
                    raise RuntimeError("rollback")
            enqueue.assert_not_called()
        self.assertFalse(GiftDelivery.objects.filter(tenant=self.tenant).exists())

    def test_task_sends_once_even_after_redis_dedup_expires(self) -> None:
        schedule_gift_mail(self.tenant, self.intent)
        delivery = GiftDelivery.objects.get(tenant=self.tenant)
        for key in ("first-transport", "second-transport-after-redis-expiry"):
            send_email_task(
                tenant_id=self.tenant.pk,
                mail_type="gift_signup",
                recipient=self.grant.email,
                context_ids={"delivery_id": delivery.pk},
                idempotency_key=key,
            )
        self.assertEqual(len(mail.outbox), 1)
        delivery.refresh_from_db()
        self.assertIsNotNone(delivery.sent_at)

    def test_send_guard_rechecks_recipient_tenant_and_expiry(self) -> None:
        schedule_gift_mail(self.tenant, self.intent)
        delivery = GiftDelivery.objects.get(tenant=self.tenant)
        for tenant, email in (
            (self.other_tenant, self.grant.email),
            (self.tenant, "foreign@example.com"),
        ):
            with (
                self.assertRaises(MailPermanent),
                gift_delivery_guard(
                    tenant.pk, {"delivery_id": delivery.pk}, email, mail_type="gift_signup"
                ),
            ):
                self.fail("ongeldige verzending doorgelaten")
        with patch("django.utils.timezone.now", return_value=self.grant.expires_at):
            with (
                self.assertRaises(MailPermanent),
                gift_delivery_guard(
                    self.tenant.pk,
                    {"delivery_id": delivery.pk},
                    self.grant.email,
                    mail_type="gift_signup",
                ),
            ):
                self.fail("verlopen verzending doorgelaten")

    def test_referral_rechecks_release_and_optout_and_uses_approved_stream(self) -> None:
        self.tenant.email_provider = "postmark"
        self.tenant.sender_domain = "mail.example.com"
        self.tenant.save()
        routes = route_config(self.tenant, self.grant.campaign)
        with override_settings(
            GIFT_REFERRAL_ROUTES=routes,
            GIFT_SHARE_BLOCK_ROUTES=routes,
            POSTMARK_SERVER_TOKEN="test-only",
        ):
            result = give_gift(
                self.tenant,
                make_gift_token(self.tenant, self.grant.pk, purpose="share"),
                "noor@example.com",
                giver_name="Anne",
                first_name="Noor",
                send_requested=True,
            )
            delivery = GiftDelivery.objects.get(tenant=self.tenant, grant_id=result.grant_id)
            kwargs = {
                "tenant_id": self.tenant.pk,
                "mail_type": "gift_referral",
                "recipient": "noor@example.com",
                "context_ids": {"delivery_id": delivery.pk},
                "idempotency_key": "referral-test",
            }
            with override_settings(GIFT_REFERRAL_ROUTES={}):
                with self.assertRaises(MailPermanent):
                    send_email_task(**kwargs)
            consent = NewsletterConsent.objects.create(
                tenant=self.tenant,
                email="noor@example.com",
                status=NewsletterConsent.Status.UNSUBSCRIBED,
                unsubscribed_at=timezone.now(),
            )
            with self.assertRaises(MailPermanent):
                send_email_task(**kwargs)
            self.assertEqual(len(mail.outbox), 0)
            consent.delete()
            send_email_task(**kwargs)
            self.assertEqual(len(mail.outbox), 1)
            self.assertEqual(mail.outbox[0].esp_extra["MessageStream"], "gift-test")  # type: ignore[union-attr]

    def test_provider_failure_leaves_delivery_retryable(self) -> None:
        schedule_gift_mail(self.tenant, self.intent)
        delivery = GiftDelivery.objects.get(tenant=self.tenant)
        kwargs = {
            "tenant_id": self.tenant.pk,
            "mail_type": "gift_signup",
            "recipient": self.grant.email,
            "context_ids": {"delivery_id": delivery.pk},
            "idempotency_key": "provider-failure-test",
        }
        with patch(
            "notifications.email_queue.tasks.EmailMultiAlternatives.send", side_effect=OSError
        ):
            with self.assertRaises(OSError):
                send_email_task(**kwargs)
        delivery.refresh_from_db()
        self.assertIsNone(delivery.sent_at)
        send_email_task(**kwargs)
        self.assertEqual(len(mail.outbox), 1)

    def test_signup_mail_has_no_share_block_and_keeps_approved_stream(self) -> None:
        self.tenant.email_provider = "postmark"
        self.tenant.sender_domain = "mail.example.com"
        self.tenant.save()
        routes = route_config(self.tenant, self.grant.campaign)
        with override_settings(
            GIFT_REFERRAL_ROUTES=routes,
            GIFT_SHARE_BLOCK_ROUTES=routes,
            POSTMARK_SERVER_TOKEN="test-only",
        ):
            for opted_out in (False, True):
                if opted_out:
                    NewsletterConsent.objects.filter(pk=self.consent.pk).update(
                        status=NewsletterConsent.Status.UNSUBSCRIBED,
                        unsubscribed_at=timezone.now(),
                    )
                intent = GiftSignupResult(self.grant.pk, "signup", f"gift:test:{opted_out}")
                schedule_gift_mail(self.tenant, intent)
                delivery = GiftDelivery.objects.get(
                    tenant=self.tenant, delivery_key=intent.delivery_key
                )
                send_email_task(
                    tenant_id=self.tenant.pk,
                    mail_type="gift_signup",
                    recipient=self.grant.email,
                    context_ids={"delivery_id": delivery.pk},
                    idempotency_key=intent.delivery_key,
                )
                msg = mail.outbox[-1]
                self.assertIn(self.grant.code, msg.body)
                self.assertNotIn("Een klein gebaar kan verder rijzen", msg.body)
                self.assertNotIn("/cadeau/doorgeven/", msg.body)
                self.assertEqual(
                    getattr(msg, "esp_extra", {}),
                    {} if opted_out else {"MessageStream": "gift-test"},
                )


class GiftConfirmMailDispatchTests(_GiftDispatchBase):
    """Bevestigmail vóór de cadeaumail: mailtype volgt de sleutel, guard volgt de status."""

    def setUp(self) -> None:
        super().setUp()
        NewsletterConsent.objects.filter(pk=self.consent.pk).update(
            status=NewsletterConsent.Status.PENDING, confirmed_at=None
        )
        self.confirm = GiftSignupResult(self.grant.pk, "signup", f"gift:confirm:{self.grant.pk}")

    def _send(self, intent: GiftSignupResult, mail_type: str) -> None:
        delivery = GiftDelivery.objects.get(tenant=self.tenant, delivery_key=intent.delivery_key)
        send_email_task(
            tenant_id=self.tenant.pk,
            mail_type=mail_type,
            recipient=self.grant.email,
            context_ids={"delivery_id": delivery.pk},
            idempotency_key=intent.delivery_key,
        )

    def _set_status(self, status: str) -> None:
        now = timezone.now()
        NewsletterConsent.objects.filter(pk=self.consent.pk).update(
            status=status,
            confirmed_at=now if status == NewsletterConsent.Status.CONFIRMED else None,
            unsubscribed_at=now if status == NewsletterConsent.Status.UNSUBSCRIBED else None,
        )

    def test_mail_type_follows_the_delivery_key(self) -> None:
        self.assertEqual(gift_mail_type("gift:confirm:7", "signup"), "gift_signup_confirm")
        self.assertEqual(
            gift_mail_type("gift:confirm-resend:7:abc", "signup"), "gift_signup_confirm"
        )
        self.assertEqual(gift_mail_type("gift:initial:7", "signup"), "gift_signup")
        self.assertEqual(gift_mail_type("gift:initial:8", "referral"), "gift_referral")

    def test_confirm_key_enqueues_the_confirm_mail_type(self) -> None:
        with patch("gifts.services.mail_dispatch.enqueue") as enqueue:
            with self.captureOnCommitCallbacks(execute=True):
                schedule_gift_mail(self.tenant, self.confirm)
                schedule_gift_mail(self.tenant, self.intent)
        types = [call.kwargs["mail_type"] for call in enqueue.call_args_list]
        self.assertEqual(types, ["gift_signup_confirm", "gift_signup"])

    def test_confirm_mail_goes_out_once_while_pending_without_code_or_campaign_route(
        self,
    ) -> None:
        self.tenant.email_provider = "postmark"
        self.tenant.sender_domain = "mail.example.com"
        self.tenant.save()
        routes = route_config(self.tenant, self.grant.campaign)
        with override_settings(GIFT_SHARE_BLOCK_ROUTES=routes, POSTMARK_SERVER_TOKEN="test-only"):
            schedule_gift_mail(self.tenant, self.confirm)
            self._send(self.confirm, "gift_signup_confirm")
            self._send(self.confirm, "gift_signup_confirm")
        self.assertEqual(len(mail.outbox), 1)
        msg = mail.outbox[0]
        self.assertIn("Bevestig mijn aanmelding", msg.body)
        self.assertNotIn(self.grant.code, msg.body)
        self.assertEqual(getattr(msg, "esp_extra", {}), {})

    def test_confirm_mail_refused_once_confirmed_or_unsubscribed(self) -> None:
        schedule_gift_mail(self.tenant, self.confirm)
        for status in (NewsletterConsent.Status.CONFIRMED, NewsletterConsent.Status.UNSUBSCRIBED):
            self._set_status(status)
            with self.assertRaises(MailPermanent):
                self._send(self.confirm, "gift_signup_confirm")
        self.assertEqual(len(mail.outbox), 0)

    def test_gift_mail_refused_while_pending_or_without_consent(self) -> None:
        schedule_gift_mail(self.tenant, self.intent)
        with self.assertRaises(MailPermanent):
            self._send(self.intent, "gift_signup")
        NewsletterConsent.objects.filter(pk=self.consent.pk).delete()
        with self.assertRaises(MailPermanent):
            self._send(self.intent, "gift_signup")
        self.assertEqual(len(mail.outbox), 0)
        delivery = GiftDelivery.objects.get(
            tenant=self.tenant, delivery_key=self.intent.delivery_key
        )
        self.assertIsNone(delivery.sent_at)

    def test_mail_type_must_match_the_delivery_key(self) -> None:
        schedule_gift_mail(self.tenant, self.confirm)
        with self.assertRaises(MailPermanent):
            self._send(self.confirm, "gift_signup")
        self._set_status(NewsletterConsent.Status.CONFIRMED)
        schedule_gift_mail(self.tenant, self.intent)
        with self.assertRaises(MailPermanent):
            self._send(self.intent, "gift_signup_confirm")
        self.assertEqual(len(mail.outbox), 0)

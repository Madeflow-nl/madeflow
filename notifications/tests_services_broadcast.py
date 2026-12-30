from __future__ import annotations

from typing import Any
from unittest.mock import patch

import fakeredis
from django.core import mail
from django.core.mail import EmailMultiAlternatives
from django.test import override_settings
from django.utils import timezone

from branding.models import BrandKit
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from customers.models import NewsletterConsent
from customers.services.newsletter_links import (
    make_mailbox_unsubscribe_url,
    make_unsubscribe_url,
)
from notifications.context._brand import _build_brand_context
from notifications.email_queue.enqueue import enqueue
from notifications.email_queue.tasks import _failed_email_fields, send_email_task
from notifications.exceptions import MailPermanent
from notifications.mail_routing import apply_routing
from notifications.provider_metadata import MAX_FIELD_NAME_LENGTH
from notifications.services import send_email
from notifications.services.broadcast import (
    broadcast_route,
    prepare_broadcast,
    prepare_list_broadcast,
)


def routes(tenant_id: int) -> dict[str, object]:
    return {
        str(tenant_id): {
            "provider": "postmark",
            "stream": "newsletter",
            "sender_domain": "mail.example.com",
            "server_id": 123,
        }
    }


class BroadcastTransportTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.email_provider = "postmark"
        self.tenant.sender_domain = "mail.example.com"
        self.tenant.save()
        self.brand = _build_brand_context(self.tenant, BrandKit.load(self.tenant))
        self.consent = NewsletterConsent.objects.create(
            tenant=self.tenant,
            email="reader@example.com",
            status="confirmed",
            confirmed_at=timezone.now(),
            source="test",
            text_version="v1",
        )
        self.enterContext(
            override_settings(
                NEWSLETTER_BROADCAST_ROUTES=routes(self.tenant.pk),
                POSTMARK_SERVER_TOKEN="test-only",
            )
        )

    def test_direct_and_queue_use_same_stream_metadata_and_optout(self) -> None:
        url = make_unsubscribe_url(self.tenant, self.consent.pk)
        kwargs: dict[str, Any] = {
            "mail_classification": "broadcast",
            "newsletter_consent_id": self.consent.pk,
        }
        self.assertTrue(
            send_email(
                "emails/base_email.html",
                {**self.brand, "subject": "Nieuws", "afmeld_url": url},
                self.consent.email,
                tenant=self.tenant,
                **kwargs,
            )
        )

        def renderer(tenant_id: int, context: dict[str, int]) -> tuple[str, str, str, str]:
            return ("Nieuws", f'<a href="{url}">Afmelden</a>', url, "test@mail.example.com")

        with (
            patch.dict(
                "notifications.email_queue.tasks.MAIL_TYPE_REGISTRY", {"newsletter_test": renderer}
            ),
            patch("notifications.email_queue.tasks.get_redis", return_value=fakeredis.FakeRedis()),
            patch("notifications.email_queue.tasks.acquire_rate_token", return_value=(True, 0.0)),
        ):
            send_email_task(
                tenant_id=self.tenant.pk,
                mail_type="newsletter_test",
                recipient=self.consent.email,
                context_ids={"consent_id": self.consent.pk},
                idempotency_key="news-1",
                **kwargs,
            )
        first, second = mail.outbox
        for msg in (first, second):
            self.assertEqual(getattr(msg, "esp_extra", {}), {"MessageStream": "newsletter"})
            metadata = getattr(msg, "metadata", {})
            self.assertEqual(metadata["newsletter_consent"], str(self.consent.pk))
            # Postmark weigert de mail (422) bij een veldnaam van meer dan 20 tekens.
            self.assertLessEqual(max(map(len, metadata)), MAX_FIELD_NAME_LENGTH)
            self.assertEqual(msg.extra_headers["List-Unsubscribe"], f"<{url}>")
            self.assertEqual(
                msg.extra_headers["List-Unsubscribe-Post"], "List-Unsubscribe=One-Click"
            )

    def test_missing_config_wrong_tenant_and_unsubscribed_never_fall_back(self) -> None:
        msg = EmailMultiAlternatives(to=[self.consent.email])
        with self.assertRaises(MailPermanent):
            prepare_broadcast(msg, self.tenant, consent_id=self.consent.pk)
        for tenant, cid in ((self.other_tenant, self.consent.pk), (self.tenant, 999999)):
            with self.assertRaises(MailPermanent):
                apply_routing(msg, tenant, classification="broadcast", consent_id=cid)
        with override_settings(NEWSLETTER_BROADCAST_ROUTES={}):
            with self.assertRaises(MailPermanent):
                broadcast_route(self.tenant)
        self.consent.status = "unsubscribed"
        self.consent.unsubscribed_at = timezone.now()
        self.consent.save()
        with self.assertRaises(MailPermanent):
            apply_routing(msg, self.tenant, classification="broadcast", consent_id=self.consent.pk)
        self.assertEqual(len(mail.outbox), 0)

    def test_queue_replay_keeps_classification_and_rechecks_later_optout(self) -> None:
        url = make_unsubscribe_url(self.tenant, self.consent.pk)

        def renderer(tenant_id: int, context: dict[str, int]) -> tuple[str, str, str, str]:
            return ("Nieuws", f'<a href="{url}">Afmelden</a>', url, "test@mail.example.com")

        with patch.dict(
            "notifications.email_queue.tasks.MAIL_TYPE_REGISTRY", {"newsletter_test": renderer}
        ):
            with patch("notifications.email_queue.enqueue.send_email_task.delay") as queued:
                enqueue(
                    self.tenant.pk,
                    "newsletter_test",
                    self.consent.email,
                    {},
                    "queued-news",
                    mail_classification="broadcast",
                    newsletter_consent_id=self.consent.pk,
                )
            kwargs = queued.call_args.kwargs
            persisted = _failed_email_fields((), dict(kwargs))
            self.assertEqual(persisted["context_ids"]["broadcast"], 1)
            self.consent.status = "unsubscribed"
            self.consent.unsubscribed_at = timezone.now()
            self.consent.save()
            with (
                patch(
                    "notifications.email_queue.tasks.get_redis", return_value=fakeredis.FakeRedis()
                ),
                patch(
                    "notifications.email_queue.tasks.acquire_rate_token", return_value=(True, 0.0)
                ),
                self.assertRaises(MailPermanent),
            ):
                send_email_task(
                    tenant_id=self.tenant.pk,
                    mail_type="newsletter_test",
                    recipient=self.consent.email,
                    context_ids=persisted["context_ids"],
                    idempotency_key="replayed-news",
                )
        self.assertEqual(len(mail.outbox), 0)

    def test_list_broadcast_requires_the_recipients_own_link_and_no_optout(self) -> None:
        sender = "Bakkerij <nieuws@mail.example.com>"
        other = make_mailbox_unsubscribe_url(self.tenant, "ander@example.com")
        msg = EmailMultiAlternatives("x", f"Afmelden: {other}", sender, ["klant@example.com"])
        msg.attach_alternative(f'<a href="{other}">Afmelden</a>', "text/html")
        with self.assertRaises(MailPermanent):
            prepare_list_broadcast(msg, self.tenant, unsubscribe_url=other, tag="t")
        own = make_mailbox_unsubscribe_url(self.tenant, "klant@example.com")
        msg = EmailMultiAlternatives("x", f"Afmelden: {own}", sender, ["klant@example.com"])
        msg.attach_alternative(f'<a href="{own}">Afmelden</a>', "text/html")
        prepare_list_broadcast(msg, self.tenant, unsubscribe_url=own, tag="nb")
        self.assertEqual(msg.extra_headers["List-Unsubscribe"], f"<{own}>")
        self.assertEqual(msg.extra_headers["List-Unsubscribe-Post"], "List-Unsubscribe=One-Click")
        self.assertEqual(getattr(msg, "metadata", {})["newsletter_tag"], "nb")
        self.consent.status, self.consent.unsubscribed_at = "unsubscribed", timezone.now()
        self.consent.confirmed_at = None
        self.consent.save()
        ours = make_unsubscribe_url(self.tenant, self.consent.pk)
        msg = EmailMultiAlternatives("x", f"Afmelden: {ours}", sender, [self.consent.email])
        msg.attach_alternative(f'<a href="{ours}">Afmelden</a>', "text/html")
        with self.assertRaisesMessage(MailPermanent, "afgemeld"):
            prepare_list_broadcast(msg, self.tenant, unsubscribe_url=ours, tag="t")
        with self.assertRaises(MailPermanent):
            prepare_list_broadcast(msg, self.other_tenant, unsubscribe_url=ours, tag="t")

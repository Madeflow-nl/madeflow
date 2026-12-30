"""Nieuwe aanmelding meldt de bakker één keer, pas na commit en zonder de aanmelding te raken."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

from django.core import mail
from django.db import transaction
from django.test import override_settings
from django.utils import timezone

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from gifts.models import GiftCampaign, GiftGrant
from gifts.services.signup import request_gift_signup
from gifts.services.signup_notice import schedule_signup_notice, send_signup_notice
from products.models import Product


class GiftSignupNoticeTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        product = Product.objects.create(tenant=self.tenant, name="Cadeau")
        self.campaign = GiftCampaign.objects.create(
            tenant=self.tenant,
            product=product,
            slug="cadeau",
            name="Cadeau",
            is_active=True,
            issuance_limit=10,
            starts_at=timezone.now(),
            ends_at=timezone.now() + timedelta(days=10),
        )
        self.tenant.notification_email = "bakker@korenschoof.test"
        self.tenant.save(update_fields=["notification_email"])
        queue = patch("gifts.services.mail_dispatch.enqueue")
        queue.start()
        self.addCleanup(queue.stop)

    def signup(self, email: str = "anne@example.com", first_name: str = "Anne") -> None:
        with self.captureOnCommitCallbacks(execute=True):
            request_gift_signup(
                self.tenant,
                self.campaign.pk,
                email,
                newsletter_requested=True,
                first_name=first_name,
            )

    def notices(self) -> list[mail.EmailMessage]:
        return [m for m in mail.outbox if m.to == ["bakker@korenschoof.test"]]

    def test_new_signup_mails_baker_once_with_name_and_address(self) -> None:
        self.signup()
        self.signup(email="ANNE@example.com")
        notices = self.notices()
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0].subject, "Nieuwe aanmelding nieuwsbrief: Anne")
        self.assertIn("anne@example.com", notices[0].body)

    def test_second_person_gets_own_notice_and_address_is_fallback_for_name(self) -> None:
        self.signup()
        self.signup(email="bert@example.com", first_name="")
        subjects = [m.subject for m in self.notices()]
        self.assertEqual(subjects[-1], "Nieuwe aanmelding nieuwsbrief: bert@example.com")
        self.assertEqual(len(subjects), 2)

    def test_rolled_back_signup_sends_no_notice(self) -> None:
        with self.captureOnCommitCallbacks(execute=True), self.assertRaises(RuntimeError):
            with transaction.atomic():
                request_gift_signup(
                    self.tenant, self.campaign.pk, "anne@example.com", newsletter_requested=True
                )
                raise RuntimeError("terugdraaien")
        self.assertEqual(self.notices(), [])
        self.assertFalse(GiftGrant.objects.filter(tenant=self.tenant).exists())

    @override_settings(BAKERY_NOTIFICATION_EMAIL="")
    def test_no_address_skips_quietly(self) -> None:
        self.tenant.notification_email = ""
        self.tenant.save(update_fields=["notification_email"])
        self.signup()
        grant = GiftGrant.objects.get(tenant=self.tenant)
        self.assertFalse(send_signup_notice(self.tenant.pk, grant.pk))
        self.assertEqual(self.notices(), [])

    def test_failing_mail_does_not_break_signup(self) -> None:
        with patch("gifts.services.signup_notice.send_email", return_value=False) as send:
            self.signup()
        send.assert_called_once()
        self.assertEqual(GiftGrant.objects.filter(tenant=self.tenant).count(), 1)

    def test_other_tenant_grant_is_never_reported(self) -> None:
        self.signup()
        grant = GiftGrant.objects.get(tenant=self.tenant)
        mail.outbox.clear()
        self.assertFalse(send_signup_notice(self.other_tenant.pk, grant.pk))
        self.assertEqual(mail.outbox, [])

    def test_schedule_waits_for_commit(self) -> None:
        self.signup()
        grant = GiftGrant.objects.get(tenant=self.tenant)
        mail.outbox.clear()
        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            schedule_signup_notice(self.tenant, grant)
        self.assertEqual(mail.outbox, [])
        self.assertEqual(len(callbacks), 1)

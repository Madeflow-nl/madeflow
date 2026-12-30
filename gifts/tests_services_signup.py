"""Aanmelden is geen mailboxbevestiging en herhaalde input geeft geen extra recht."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch
from uuid import UUID

from django.core import mail
from django.db import transaction
from django.test import override_settings
from django.utils import timezone

from core.models import ActivityLog
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from customers.models import Customer, NewsletterConsent, NewsletterConsentEvent
from gifts.models import GiftCampaign, GiftDelivery, GiftGrant
from gifts.services.credentials import InvalidGiftCredential, load_gift_token, make_gift_token
from gifts.services.referral import give_gift
from gifts.services.signup import (
    RESEND_MESSAGE,
    SIGNUP_MESSAGE,
    GiftCampaignFullError,
    GiftSignupError,
    confirm_gift_signup,
    newsletter_text,
    request_gift_resend,
    request_gift_signup,
)
from gifts.tests_services_referral import route_config
from products.models import Product


class GiftSignupTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        clock = patch("django.core.signing.time.time", return_value=timezone.now().timestamp())
        clock.start()
        self.addCleanup(clock.stop)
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
        self.email = "anne@example.com"

    def signup(self, email: str = "anne@example.com") -> int:
        result = request_gift_signup(
            self.tenant, self.campaign.pk, email, newsletter_requested=True, first_name="Anne"
        )
        assert result.grant_id is not None
        return result.grant_id

    def test_signup_repetition_is_neutral_and_pending_without_customer_or_mail(self) -> None:
        customers = Customer.objects.filter(tenant=self.tenant).count()
        first = request_gift_signup(
            self.tenant, self.campaign.pk, self.email, newsletter_requested=True
        )
        again = request_gift_signup(
            self.tenant, self.campaign.pk, self.email.upper(), newsletter_requested=True
        )
        self.assertEqual(first.public_response, again.public_response)
        self.assertEqual(first.grant_id, again.grant_id)
        self.assertTrue(first.delivery_key)
        self.assertFalse(again.delivery_key)
        self.assertEqual(NewsletterConsent.objects.get(tenant=self.tenant).status, "pending")
        self.assertEqual(Customer.objects.filter(tenant=self.tenant).count(), customers)
        self.assertEqual(len(mail.outbox), 0)
        audit = ActivityLog.objects.filter(tenant=self.tenant, action="gift_signup_requested")
        self.assertEqual(audit.count(), 2)
        self.assertNotIn(self.email, str(list(audit.values("changes", "target_label"))))

    def test_existing_customer_and_confirmed_reader_can_participate_once(self) -> None:
        NewsletterConsent.objects.create(
            tenant=self.tenant,
            email=self.customer.email,
            status="confirmed",
            confirmed_at=timezone.now(),
            source="reader",
            text_version="earlier",
        )
        grant_id = self.signup(self.customer.email)
        self.assertEqual(self.signup(self.customer.email), grant_id)
        self.assertEqual(NewsletterConsent.objects.get(tenant=self.tenant).text_version, "earlier")
        self.assertEqual(len(mail.outbox), 0)

    def test_token_read_is_pure_and_mail_click_confirms_exactly_once(self) -> None:
        grant_id = self.signup()
        token = make_gift_token(self.tenant, grant_id, purpose="confirm")
        load_gift_token(self.tenant, token, purpose="confirm")
        self.assertEqual(NewsletterConsent.objects.get(tenant=self.tenant).status, "pending")
        for _ in range(2):
            self.assertTrue(confirm_gift_signup(self.tenant, token))
        consent = NewsletterConsent.objects.get(tenant=self.tenant)
        self.assertEqual((consent.status, consent.source), ("confirmed", "gift_mail_click"))
        self.assertEqual(NewsletterConsentEvent.objects.filter(tenant=self.tenant).count(), 2)
        audit = ActivityLog.objects.filter(tenant=self.tenant, action="gift_signup_confirmed")
        self.assertEqual(list(audit.values_list("target_id", flat=True)), [grant_id])
        self.assertNotIn(self.email, str(list(audit.values("changes", "target_label"))))
        self.assertEqual(GiftGrant.objects.get(tenant=self.tenant, pk=grant_id).first_name, "Anne")
        self.assertEqual(len(mail.outbox), 0)

    def test_bevestigen_telt_tegen_de_limiet_en_weigert_bij_vol(self) -> None:
        """B9: pas de klik telt; is de limiet dan vol, geen recht en geen bevestiging."""
        self.campaign.issuance_limit = 1
        self.campaign.save(update_fields=["issuance_limit"])
        eerste = self.signup("eerste@example.com")
        tweede = self.signup("tweede@example.com")  # mag: nog niets bevestigd
        self.assertTrue(
            confirm_gift_signup(
                self.tenant, make_gift_token(self.tenant, eerste, purpose="confirm")
            )
        )
        self.assertIsNotNone(GiftGrant.objects.get(pk=eerste).confirmed_at)
        with self.assertRaises(GiftCampaignFullError):
            confirm_gift_signup(
                self.tenant, make_gift_token(self.tenant, tweede, purpose="confirm")
            )
        self.assertIsNone(GiftGrant.objects.get(pk=tweede).confirmed_at)
        consent = NewsletterConsent.objects.get(tenant=self.tenant, email="tweede@example.com")
        self.assertEqual(consent.status, "pending")

    def test_bestaande_lezer_telt_meteen(self) -> None:
        NewsletterConsent.objects.create(
            tenant=self.tenant,
            email="lezer@example.com",
            status="confirmed",
            confirmed_at=timezone.now(),
            source="reader",
            text_version="earlier",
        )
        grant_id = self.signup("lezer@example.com")
        self.assertIsNotNone(GiftGrant.objects.get(pk=grant_id).confirmed_at)

    def test_wrong_scope_tenant_or_missing_token_fail_without_consent(self) -> None:
        grant_id = self.signup()
        share = make_gift_token(self.tenant, grant_id, purpose="share")
        checkout = make_gift_token(self.tenant, grant_id, purpose="checkout")
        confirm = make_gift_token(self.tenant, grant_id, purpose="confirm")
        for tenant, token in (
            (self.tenant, share),
            (self.tenant, checkout),
            (self.other_tenant, confirm),
            (self.tenant, ""),
        ):
            with self.subTest(token=bool(token)), self.assertRaises(InvalidGiftCredential):
                confirm_gift_signup(tenant, token)
        with self.assertRaises(GiftSignupError):
            request_gift_signup(
                self.tenant, self.campaign.pk, self.email, newsletter_requested=False
            )
        self.assertEqual(NewsletterConsent.objects.get(tenant=self.tenant).status, "pending")

    def test_mail_click_never_resubscribes_an_earlier_unsubscribe(self) -> None:
        NewsletterConsent.objects.create(
            tenant=self.tenant,
            email=self.email,
            status="unsubscribed",
            unsubscribed_at=timezone.now(),
        )
        grant_id = self.signup()
        token = make_gift_token(self.tenant, grant_id, purpose="confirm")
        self.assertFalse(confirm_gift_signup(self.tenant, token))
        self.assertEqual(NewsletterConsent.objects.get(tenant=self.tenant).status, "unsubscribed")
        self.assertFalse(
            ActivityLog.objects.filter(tenant=self.tenant, action="gift_signup_confirmed").exists()
        )

    def test_mail_click_of_a_passed_on_gift_never_subscribes_the_recipient(self) -> None:
        grant_id = self.signup()
        share = make_gift_token(self.tenant, grant_id, purpose="share")
        self.tenant.email_provider, self.tenant.sender_domain = "postmark", "mail.example.com"
        self.tenant.save()
        with (
            override_settings(
                GIFT_REFERRAL_ROUTES=route_config(self.tenant, self.campaign),
                POSTMARK_SERVER_TOKEN="local-test-only",
            ),
            patch("gifts.services.mail_dispatch.enqueue"),
        ):
            give_gift(
                self.tenant,
                share,
                "bo@example.com",
                giver_name="Anne",
                first_name="Bo",
                send_requested=True,
            )
        recipient = GiftGrant.objects.get(tenant=self.tenant, email="bo@example.com")
        token = make_gift_token(self.tenant, recipient.pk, purpose="confirm")
        with self.assertRaises(GiftSignupError):
            confirm_gift_signup(self.tenant, token)
        self.assertFalse(
            NewsletterConsent.objects.filter(tenant=self.tenant, email="bo@example.com").exists()
        )

    def test_closed_or_foreign_campaign_gives_same_public_response_without_consent(self) -> None:
        first = request_gift_signup(
            self.tenant, self.campaign.pk, self.email, newsletter_requested=True
        )
        foreign = request_gift_signup(
            self.other_tenant, self.campaign.pk, self.email, newsletter_requested=True
        )
        self.campaign.is_active = False
        self.campaign.save()
        closed = request_gift_signup(
            self.tenant, self.campaign.pk, "noor@example.com", newsletter_requested=True
        )
        self.assertEqual(first.public_response, foreign.public_response)
        self.assertEqual(first.public_response, closed.public_response)
        self.assertIsNone(closed.grant_id)
        self.assertFalse(NewsletterConsent.objects.filter(tenant=self.other_tenant).exists())
        self.assertFalse(
            NewsletterConsent.objects.filter(tenant=self.tenant, email="noor@example.com").exists()
        )

    def test_resend_is_explicit_neutral_and_preserves_right_without_new_signup(self) -> None:
        grant_id = self.signup()
        before = GiftGrant.objects.get(tenant=self.tenant, pk=grant_id)
        key = UUID("11111111-1111-4111-8111-111111111111")
        first = request_gift_resend(
            self.tenant, self.campaign.pk, self.email, resend_requested=True, request_id=key
        )
        again = request_gift_resend(
            self.tenant, self.campaign.pk, self.email, resend_requested=True, request_id=key
        )
        missing = request_gift_resend(
            self.tenant, self.campaign.pk, "noor@example.com", resend_requested=True, request_id=key
        )
        self.assertEqual(first.delivery_key, again.delivery_key)
        self.assertEqual(first.public_response, missing.public_response)
        self.assertIsNone(missing.grant_id)
        with self.assertRaises(GiftSignupError):
            request_gift_resend(
                self.tenant, self.campaign.pk, self.email, resend_requested=False, request_id=key
            )
        after = GiftGrant.objects.get(tenant=self.tenant, pk=grant_id)
        self.assertEqual((before.code, before.expires_at), (after.code, after.expires_at))

    def test_failure_rolls_back_participation_and_pending_consent(self) -> None:
        with self.assertRaises(RuntimeError), transaction.atomic():
            self.signup()
            raise RuntimeError("afgebroken")
        self.assertFalse(GiftGrant.objects.filter(tenant=self.tenant).exists())
        self.assertFalse(NewsletterConsent.objects.filter(tenant=self.tenant).exists())

    def test_expired_or_foreign_resend_does_not_create_mail_intent(self) -> None:
        grant_id = self.signup()
        grant = GiftGrant.objects.get(tenant=self.tenant, pk=grant_id)
        key = UUID("11111111-1111-4111-8111-111111111111")
        with patch("django.utils.timezone.now", return_value=grant.expires_at):
            result = request_gift_resend(
                self.tenant, self.campaign.pk, self.email, resend_requested=True, request_id=key
            )
            self.assertFalse(result.delivery_key)
        result = request_gift_resend(
            self.other_tenant, self.campaign.pk, self.email, resend_requested=True, request_id=key
        )
        self.assertFalse(result.delivery_key)

    def test_public_repeat_cannot_replace_existing_name(self) -> None:
        grant_id = self.signup()
        request_gift_signup(
            self.tenant,
            self.campaign.pk,
            self.email,
            newsletter_requested=True,
            first_name="Andere",
        )
        self.assertEqual(GiftGrant.objects.get(tenant=self.tenant, pk=grant_id).first_name, "Anne")

    # Sinds sep 2026: eerst de bevestigmail, de cadeaumail pas na bevestigen.
    def keys(self) -> list[str]:
        return sorted(
            GiftDelivery.objects.filter(tenant=self.tenant).values_list("delivery_key", flat=True)
        )

    def test_signup_plans_only_the_confirm_mail_and_repeat_plans_nothing(self) -> None:
        with patch("gifts.services.mail_dispatch.enqueue"):
            grant_id = self.signup()
            self.signup()
        self.assertEqual(self.keys(), [f"gift:confirm:{grant_id}"])

    def test_confirm_plans_the_gift_mail_exactly_once(self) -> None:
        with patch("gifts.services.mail_dispatch.enqueue"):
            grant_id = self.signup()
            token = make_gift_token(self.tenant, grant_id, purpose="confirm")
            for _ in range(2):
                self.assertTrue(confirm_gift_signup(self.tenant, token))
        self.assertEqual(self.keys(), [f"gift:confirm:{grant_id}", f"gift:initial:{grant_id}"])

    def test_earlier_unsubscribe_gets_no_gift_mail_from_a_click(self) -> None:
        with patch("gifts.services.mail_dispatch.enqueue"):
            grant_id = self.signup()
            NewsletterConsent.objects.filter(tenant=self.tenant).update(
                status=NewsletterConsent.Status.UNSUBSCRIBED, unsubscribed_at=timezone.now()
            )
            token = make_gift_token(self.tenant, grant_id, purpose="confirm")
            self.assertFalse(confirm_gift_signup(self.tenant, token))
        self.assertEqual(self.keys(), [f"gift:confirm:{grant_id}"])

    def test_resend_while_pending_sends_the_confirm_mail_again(self) -> None:
        key = UUID("22222222-2222-4222-8222-222222222222")
        with patch("gifts.services.mail_dispatch.enqueue") as enqueue:
            with self.captureOnCommitCallbacks(execute=True):
                grant_id = self.signup()
                for _ in range(2):
                    request_gift_resend(
                        self.tenant,
                        self.campaign.pk,
                        self.email,
                        resend_requested=True,
                        request_id=key,
                    )
        resend = f"gift:confirm-resend:{grant_id}:{key}"
        self.assertEqual(set(self.keys()), {f"gift:confirm:{grant_id}", resend})
        types = [call.kwargs["mail_type"] for call in enqueue.call_args_list]
        self.assertEqual(types, ["gift_signup_confirm", "gift_signup_confirm"])

    def test_resend_after_confirm_or_unsubscribe_sends_the_gift_mail(self) -> None:
        with patch("gifts.services.mail_dispatch.enqueue"):
            grant_id = self.signup()
            confirm_gift_signup(
                self.tenant, make_gift_token(self.tenant, grant_id, purpose="confirm")
            )
            for status, key in (
                ("confirmed", UUID("33333333-3333-4333-8333-333333333333")),
                ("unsubscribed", UUID("44444444-4444-4444-8444-444444444444")),
            ):
                if status == "unsubscribed":
                    NewsletterConsent.objects.filter(tenant=self.tenant).update(
                        status=status, unsubscribed_at=timezone.now()
                    )
                result = request_gift_resend(
                    self.tenant, self.campaign.pk, self.email, resend_requested=True, request_id=key
                )
                self.assertEqual(result.delivery_key, f"gift:resend:{grant_id}:{key}")

    def test_confirmed_reader_or_earlier_unsubscribe_gets_the_gift_mail_right_away(self) -> None:
        for email, status in (
            ("lezer@example.com", NewsletterConsent.Status.CONFIRMED),
            ("weg@example.com", NewsletterConsent.Status.UNSUBSCRIBED),
        ):
            NewsletterConsent.objects.create(
                tenant=self.tenant,
                email=email,
                status=status,
                confirmed_at=timezone.now(),
                unsubscribed_at=(
                    timezone.now() if status == NewsletterConsent.Status.UNSUBSCRIBED else None
                ),
                source="reader",
                text_version="earlier",
            )
            with patch("gifts.services.mail_dispatch.enqueue"):
                grant_id = self.signup(email)
            keys = GiftDelivery.objects.filter(tenant=self.tenant, grant_id=grant_id)
            self.assertEqual(
                list(keys.values_list("delivery_key", flat=True)), [f"gift:initial:{grant_id}"]
            )
            consent = NewsletterConsent.objects.get(tenant=self.tenant, email=email)
            self.assertEqual((consent.status, consent.text_version), (status, "earlier"))

    def test_resend_answer_is_neutral_and_differs_from_signup(self) -> None:
        key = UUID("55555555-5555-4555-8555-555555555555")
        with patch("gifts.services.mail_dispatch.enqueue"):
            signup = request_gift_signup(
                self.tenant, self.campaign.pk, self.email, newsletter_requested=True
            )
            known = request_gift_resend(
                self.tenant, self.campaign.pk, self.email, resend_requested=True, request_id=key
            )
            unknown = request_gift_resend(
                self.tenant,
                self.campaign.pk,
                "x@example.com",
                resend_requested=True,
                request_id=key,
            )
        self.assertEqual(signup.public_response, {"message": SIGNUP_MESSAGE})
        self.assertEqual(known.public_response, {"message": RESEND_MESSAGE})
        self.assertEqual(unknown.public_response, known.public_response)

    def test_old_signup_who_lost_the_gift_mail_gets_it_again_after_the_new_click(self) -> None:
        key = UUID("66666666-6666-4666-8666-666666666666")
        with patch("gifts.services.mail_dispatch.enqueue"):
            grant_id = self.signup()
            # Oude route: de cadeaumail met code ging al uit, aanvraag bleef pending.
            GiftDelivery.objects.filter(grant_id=grant_id).update(
                delivery_key=f"gift:initial:{grant_id}", sent_at=timezone.now()
            )
            token = make_gift_token(self.tenant, grant_id, purpose="confirm")
            # Klik op de oude bestelknop: geen tweede cadeaumail.
            self.assertTrue(confirm_gift_signup(self.tenant, token))
            self.assertEqual(self.keys(), [f"gift:initial:{grant_id}"])
            NewsletterConsent.objects.filter(tenant=self.tenant).update(
                status="pending", confirmed_at=None
            )
            # Code kwijt: opnieuw sturen geeft de bevestigmail, de klik dan de cadeaumail.
            request_gift_resend(
                self.tenant, self.campaign.pk, self.email, resend_requested=True, request_id=key
            )
            self.assertTrue(confirm_gift_signup(self.tenant, token))
        self.assertIn(f"gift:resend:{grant_id}:bevestigd", self.keys())


class NewsletterTextTests(TwoTenantTestCase):
    def test_zin_noemt_de_eigen_bakkerij_letterlijk(self) -> None:
        self.tenant.name = "Bakkerij Korenschoof"
        self.assertEqual(
            newsletter_text(self.tenant),
            "Ja, ik ontvang graag af en toe berichten van Bakkerij Korenschoof. "
            "Afmelden kan in iedere mail.",
        )

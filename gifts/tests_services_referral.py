"""Een doorgave is atomisch, tenantgebonden en vereist afzonderlijke mailvrijgave."""

from __future__ import annotations

import json
import os
import runpy
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from io import StringIO
from threading import Barrier
from typing import Any
from unittest import skipUnless
from unittest.mock import patch

from django.db import connection, connections, transaction
from django.test import TransactionTestCase, override_settings
from django.utils import timezone

from core.models import ActivityLog, Tenant
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from customers.models import NewsletterConsent
from gifts.models import GiftCampaign, GiftGrant
from gifts.services.credentials import InvalidGiftCredential, make_gift_token
from gifts.services.issuance import ISSUANCE_REASONS, GiftIssuanceError, issue_signup_gift
from gifts.services.referral import (
    SHARE_FAILURE_REASONS,
    GiftReferralError,
    give_gift,
    recipient_fingerprint,
    record_share_attempt,
    referral_route,
    share_block_route,
)
from products.models import Product


def route_config(tenant: Tenant, campaign: GiftCampaign) -> dict[str, object]:
    return {
        f"{tenant.pk}:{campaign.pk}": {
            "approval_reference": "local-test-only",
            "provider": "postmark",
            "sender_domain": "mail.example.com",
            "stream": "gift-test",
            "server_id": "123",
            "classification": "broadcast",
        }
    }


class GiftReferralTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.email_provider, self.tenant.sender_domain = "postmark", "mail.example.com"
        self.tenant.save()
        product = Product.objects.create(tenant=self.tenant, name="Brood")
        self.campaign = GiftCampaign.objects.create(
            tenant=self.tenant,
            product=product,
            slug="gift",
            name="Cadeau",
            is_active=True,
            issuance_limit=10,
            starts_at=timezone.now(),
            ends_at=timezone.now() + timedelta(days=10),
        )
        self.giver, _ = issue_signup_gift(self.tenant, self.campaign.pk, "sam@example.com")
        # Een gever heeft zijn cadeaumail (met deellink) pas na bevestigen (B9).
        GiftGrant.objects.filter(pk=self.giver.pk).update(confirmed_at=timezone.now())
        self.token = make_gift_token(self.tenant, self.giver.pk, purpose="share")
        self.enterContext(
            override_settings(
                GIFT_REFERRAL_ROUTES=route_config(self.tenant, self.campaign),
                POSTMARK_SERVER_TOKEN="local-test-only",
            )
        )

    def give(self, email: str = "anne@example.com", token: str | None = None) -> int:
        result = give_gift(
            self.tenant,
            token or self.token,
            email,
            giver_name="Sam",
            first_name="Anne",
            send_requested=True,
        )
        assert result.grant_id is not None
        return result.grant_id

    def test_retry_keeps_one_recipient_and_giver_keeps_own_bread(self) -> None:
        first = self.give()
        self.assertEqual(self.give(" ANNE@example.com "), first)
        recipient = GiftGrant.objects.get(tenant=self.tenant, pk=first)
        self.assertEqual((recipient.giver_name, recipient.first_name), ("Sam", "Anne"))
        self.assertEqual(recipient.referred_by_id, self.giver.pk)
        self.giver.refresh_from_db()
        self.assertIsNone(self.giver.order_id)
        self.assertTrue(self.giver.code)
        self.assertEqual(GiftGrant.objects.filter(tenant=self.tenant).count(), 2)
        self.assertFalse(NewsletterConsent.objects.filter(tenant=self.tenant).exists())

    def test_recipient_can_pass_on_a_new_right_with_own_ninety_days(self) -> None:
        first = self.give()
        token = make_gift_token(self.tenant, first, purpose="share")
        with patch("django.utils.timezone.now", return_value=timezone.now() + timedelta(days=2)):
            second = self.give("noor@example.com", token)
        recipient = GiftGrant.objects.get(tenant=self.tenant, pk=second)
        self.assertEqual(recipient.referred_by_id, first)
        self.assertEqual(recipient.expires_at, self.giver.expires_at + timedelta(days=2))

    def test_self_existing_and_second_recipient_fail_without_using_new_chance(self) -> None:
        issue_signup_gift(self.tenant, self.campaign.pk, "existing@example.com")
        for email in (self.giver.email, "existing@example.com"):
            with self.assertRaises(GiftReferralError):
                self.give(email)
        self.give()
        with self.assertRaises(GiftReferralError):
            self.give("noor@example.com")

    def test_missing_route_or_mismatched_provider_is_closed_even_directly(self) -> None:
        self.assertEqual(referral_route(self.tenant, self.campaign)["stream"], "gift-test")
        with override_settings(GIFT_REFERRAL_ROUTES={}):
            with self.assertRaises(GiftReferralError):
                self.give()
        self.tenant.email_provider = "mailgun"
        with self.assertRaises(GiftReferralError):
            referral_route(self.tenant, self.campaign)
        self.assertFalse(
            GiftGrant.objects.filter(tenant=self.tenant, referred_by=self.giver).exists()
        )

    def test_unsubscribed_recipient_does_not_consume_the_givers_chance(self) -> None:
        NewsletterConsent.objects.create(
            tenant=self.tenant,
            email="noor@example.com",
            status=NewsletterConsent.Status.UNSUBSCRIBED,
            unsubscribed_at=timezone.now(),
        )
        with self.assertRaises(GiftReferralError):
            self.give("noor@example.com")
        self.assertFalse(
            GiftGrant.objects.filter(tenant=self.tenant, referred_by=self.giver).exists()
        )
        self.give("anne@example.com")

    def test_wrong_tenant_scope_and_missing_intent_fail(self) -> None:
        confirm = make_gift_token(self.tenant, self.giver.pk, purpose="confirm")
        for tenant, token in ((self.other_tenant, self.token), (self.tenant, confirm)):
            with self.assertRaises(InvalidGiftCredential):
                give_gift(
                    tenant,
                    token,
                    "anne@example.com",
                    giver_name="Sam",
                    first_name="Anne",
                    send_requested=True,
                )
        with self.assertRaises(GiftReferralError):
            give_gift(
                self.tenant,
                self.token,
                "anne@example.com",
                giver_name="Sam",
                first_name="Anne",
                send_requested=False,
            )

    def test_incomplete_approval_domain_or_provider_key_cannot_open_route(self) -> None:
        for missing in ("approval_reference", "sender_domain", "classification", "stream"):
            route = dict(referral_route(self.tenant, self.campaign))
            del route[missing]
            with (
                self.subTest(missing=missing),
                override_settings(
                    GIFT_REFERRAL_ROUTES={f"{self.tenant.pk}:{self.campaign.pk}": route}
                ),
            ):
                with self.assertRaises(GiftReferralError):
                    self.give()
        with override_settings(POSTMARK_SERVER_TOKEN=""):
            with self.assertRaises(GiftReferralError):
                self.give()

    def test_capacity_and_outer_rollback_preserve_unused_chance(self) -> None:
        with self.assertRaises(RuntimeError), transaction.atomic():
            self.give()
            raise RuntimeError("rollback")
        self.assertFalse(
            GiftGrant.objects.filter(tenant=self.tenant, referred_by=self.giver).exists()
        )
        self.campaign.issuance_limit = 1
        self.campaign.save()
        with self.assertRaises(GiftIssuanceError):
            self.give()

    def test_referral_release_is_not_approval_for_share_block(self) -> None:
        with self.assertRaises(GiftReferralError):
            share_block_route(self.tenant, self.campaign)
        with override_settings(GIFT_SHARE_BLOCK_ROUTES=route_config(self.tenant, self.campaign)):
            self.assertEqual(share_block_route(self.tenant, self.campaign)["stream"], "gift-test")

    def _settings_from_env(self, **env: str) -> dict[str, Any]:
        """Draai settings/base.py opnieuw met deze omgeving, zonder de live settings te raken."""
        with (
            patch.dict(os.environ, env),
            patch("sys.stderr", new_callable=StringIO),
        ):
            return runpy.run_module("bakery_backoffice.settings.base", run_name="gift_env_check")

    def test_env_json_opens_referral_and_share_block_and_empty_or_invalid_stays_closed(
        self,
    ) -> None:
        raw = json.dumps(route_config(self.tenant, self.campaign))
        loaded = self._settings_from_env(
            GIFT_REFERRAL_ROUTES_JSON=raw, GIFT_SHARE_BLOCK_ROUTES_JSON=raw
        )
        with override_settings(
            GIFT_REFERRAL_ROUTES=loaded["GIFT_REFERRAL_ROUTES"],
            GIFT_SHARE_BLOCK_ROUTES=loaded["GIFT_SHARE_BLOCK_ROUTES"],
        ):
            self.assertEqual(referral_route(self.tenant, self.campaign)["stream"], "gift-test")
            self.assertEqual(share_block_route(self.tenant, self.campaign)["stream"], "gift-test")
        for value in ("", "{kapot", "[1]"):
            loaded = self._settings_from_env(
                GIFT_REFERRAL_ROUTES_JSON=value, GIFT_SHARE_BLOCK_ROUTES_JSON=value
            )
            with (
                self.subTest(value=value),
                override_settings(
                    GIFT_REFERRAL_ROUTES=loaded["GIFT_REFERRAL_ROUTES"],
                    GIFT_SHARE_BLOCK_ROUTES=loaded["GIFT_SHARE_BLOCK_ROUTES"],
                ),
            ):
                self.assertEqual(loaded["GIFT_REFERRAL_ROUTES"], {})
                with self.assertRaises(GiftReferralError):
                    referral_route(self.tenant, self.campaign)
                with self.assertRaises(GiftReferralError):
                    share_block_route(self.tenant, self.campaign)

    def reason_of(self, email: str = "anne@example.com", **kwargs: Any) -> str:
        """Interne redencode van een geweigerde doorgave; de klanttekst blijft gelijk."""
        args: dict[str, Any] = {"giver_name": "Sam", "first_name": "Anne", "send_requested": True}
        args.update(kwargs)
        with self.assertRaises((GiftReferralError, GiftIssuanceError)) as caught:
            give_gift(self.tenant, self.token, email, **args)
        error = caught.exception
        assert isinstance(error, GiftReferralError | GiftIssuanceError)
        self.assertIn(str(error), (str(GiftReferralError()), str(GiftIssuanceError())))
        return error.reason

    def test_each_refusal_carries_its_own_reason(self) -> None:
        issue_signup_gift(self.tenant, self.campaign.pk, "existing@example.com")
        NewsletterConsent.objects.create(
            tenant=self.tenant,
            email="noor@example.com",
            status=NewsletterConsent.Status.UNSUBSCRIBED,
            unsubscribed_at=timezone.now(),
        )
        self.assertEqual(self.reason_of(send_requested=False), "niet_bevestigd")
        self.assertEqual(self.reason_of(giver_name=" "), "naam_ongeldig")
        self.assertEqual(self.reason_of(first_name="x" * 81), "naam_ongeldig")
        self.assertEqual(self.reason_of("geen-adres"), "adres_ongeldig")
        self.assertEqual(self.reason_of("existing@example.com"), "ontvanger_heeft_cadeau")
        self.assertEqual(self.reason_of(self.giver.email), "ontvanger_heeft_cadeau")
        self.assertEqual(self.reason_of("noor@example.com"), "ontvanger_afgemeld")
        with override_settings(GIFT_REFERRAL_ROUTES={}):
            self.assertEqual(self.reason_of(), "geen_vrijgave")
        self.give()
        self.assertEqual(self.reason_of("lies@example.com"), "al_doorgegeven_ander_adres")

    def test_closed_campaign_reason_comes_from_issuance(self) -> None:
        GiftCampaign.objects.filter(pk=self.campaign.pk).update(is_active=False)
        self.assertEqual(self.reason_of(), "campagne_dicht")

    def test_unknown_reason_is_stored_as_onbekend(self) -> None:
        self.assertEqual(GiftReferralError().reason, "onbekend")
        self.assertEqual(GiftReferralError("vrije tekst <b>").reason, "onbekend")
        self.assertEqual(GiftIssuanceError("ontvanger_afgemeld").reason, "onbekend")
        self.assertEqual(GiftIssuanceError("campagne_dicht").reason, "campagne_dicht")
        self.assertTrue(set(ISSUANCE_REASONS) <= set(SHARE_FAILURE_REASONS))

    def test_record_share_attempt_keeps_reason_and_fingerprint_never_the_address(self) -> None:
        record_share_attempt(
            self.tenant,
            self.giver,
            outcome="failed",
            reason="ontvanger_heeft_cadeau",
            recipient_email=" Anne@Example.com ",
        )
        entry = ActivityLog.objects.get(tenant=self.tenant, action="gift_share_failed")
        self.assertEqual((entry.target_type, entry.target_id), ("gift_grant", self.giver.pk))
        self.assertIsNone(entry.actor)
        self.assertEqual(entry.changes["reason"], "ontvanger_heeft_cadeau")
        self.assertEqual(entry.changes["ontvanger"], recipient_fingerprint("anne@example.com"))
        self.assertEqual(len(entry.changes["ontvanger"]), 64)
        self.assertNotIn("anne", json.dumps(entry.changes).lower())

    def test_record_share_attempt_is_fail_closed_on_reason_fields_and_address(self) -> None:
        record_share_attempt(
            self.tenant,
            self.giver,
            outcome="failed",
            reason="<script>",
            recipient_email="geen-adres",
            fields=["email", "verzonnen_veld"],
        )
        entry = ActivityLog.objects.get(tenant=self.tenant, action="gift_share_failed")
        self.assertEqual(entry.changes, {"reason": "onbekend", "velden": ["email"]})
        record_share_attempt(self.tenant, self.giver, outcome="preview")
        preview = ActivityLog.objects.get(tenant=self.tenant, action="gift_share_preview")
        self.assertEqual(preview.changes, {})
        with self.assertRaises(ValueError):
            record_share_attempt(self.tenant, self.giver, outcome="gelukt")
        with self.assertRaises(ValueError):
            record_share_attempt(self.other_tenant, self.giver, outcome="preview")


@skipUnless(connection.vendor == "postgresql", "Echte rijlocks vereisen PostgreSQL")
class GiftReferralConcurrencyTests(FrozenTimeMixin, TransactionTestCase):
    # Bewust gecommitte fixtures voor onafhankelijke connecties.
    def test_two_recipients_compete_for_one_chance(self) -> None:
        tenant = Tenant.objects.create(
            name="Race",
            slug="race",
            domain="race.test",
            email_provider="postmark",
            sender_domain="mail.example.com",
        )
        product = Product.objects.create(tenant=tenant, name="Brood")
        campaign = GiftCampaign.objects.create(
            tenant=tenant,
            product=product,
            slug="gift",
            name="Cadeau",
            is_active=True,
            issuance_limit=10,
            starts_at=timezone.now(),
            ends_at=timezone.now() + timedelta(days=10),
        )
        giver, _ = issue_signup_gift(tenant, campaign.pk, "sam@example.com")
        token = make_gift_token(tenant, giver.pk, purpose="share")
        barrier = Barrier(2)

        def invoke(email: str) -> int | None:
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SET lock_timeout = '3s'")
                barrier.wait(timeout=5)
                return give_gift(
                    tenant, token, email, giver_name="Sam", first_name="Vriend", send_requested=True
                ).grant_id
            except GiftReferralError:
                return None
            finally:
                connections.close_all()

        with (
            override_settings(
                GIFT_REFERRAL_ROUTES=route_config(tenant, campaign),
                POSTMARK_SERVER_TOKEN="local-test-only",
            ),
            patch("gifts.services.mail_dispatch.enqueue"),
        ):
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [
                    pool.submit(invoke, email) for email in ("anne@example.com", "noor@example.com")
                ]
                results = [future.result(timeout=10) for future in futures]
        self.assertEqual(sum(value is not None for value in results), 1)
        self.assertEqual(GiftGrant.objects.filter(tenant=tenant, referred_by=giver).count(), 1)

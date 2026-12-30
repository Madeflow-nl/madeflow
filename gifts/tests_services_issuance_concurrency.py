"""Echte afzonderlijke PostgreSQL-transacties voor uitgifte en campagne-isolatie."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest import skipUnless
from unittest.mock import patch

from django.db import connection, connections, transaction
from django.test import TransactionTestCase
from django.utils import timezone

from core.models import Tenant
from core.test_base import FrozenTimeMixin
from customers.models import NewsletterConsent
from gifts.models import GiftCampaign, GiftDelivery, GiftGrant
from gifts.services.credentials import make_gift_token
from gifts.services.issuance import GiftIssuanceError, issue_signup_gift
from gifts.services.signup import (
    NEWSLETTER_TEXT_VERSION,
    GiftCampaignFullError,
    confirm_gift_signup,
)
from products.models import Product


@skipUnless(connection.vendor == "postgresql", "Echte rijlocks vereisen PostgreSQL")
class GiftIssuanceConcurrencyTests(FrozenTimeMixin, TransactionTestCase):
    # Bewust schone DB: fixtures moeten gecommit zichtbaar zijn voor andere connecties.
    def setUp(self) -> None:
        super().setUp()
        self.tenant = Tenant.objects.create(name="Cadeau", slug="race", domain="race.test")
        self.campaign = self._campaign(self.tenant)

    def _campaign(self, tenant: Tenant) -> GiftCampaign:
        product = Product.objects.create(tenant=tenant, name="Cadeaubrood")
        return GiftCampaign.objects.create(
            tenant=tenant,
            product=product,
            slug="cadeau",
            name="Cadeau",
            is_active=True,
            issuance_limit=1,
            starts_at=timezone.now(),
            ends_at=timezone.now() + timedelta(days=10),
        )

    def _request(
        self, tenant: Tenant, campaign: GiftCampaign, email: str, barrier: Barrier | None = None
    ) -> tuple[int, bool] | None:
        try:
            with connection.cursor() as cursor:
                cursor.execute("SET lock_timeout = '3s'")
            if barrier is not None:
                barrier.wait(timeout=5)
            grant, created = issue_signup_gift(tenant, campaign.pk, email)
            return grant.pk, created
        except GiftIssuanceError:
            return None
        finally:
            connections.close_all()

    def test_simultaneous_pending_signups_do_not_consume_limit(self) -> None:
        barrier = Barrier(2)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(self._request, self.tenant, self.campaign, email, barrier)
                for email in ("anne@example.com", "noor@example.com")
            ]
            results = [future.result(timeout=10) for future in futures]
        self.assertEqual(sum(result is not None for result in results), 2)
        self.assertEqual(GiftGrant.objects.filter(tenant=self.tenant).count(), 2)
        self.assertFalse(
            GiftGrant.objects.filter(tenant=self.tenant, confirmed_at__isnull=False).exists()
        )

    def test_simultaneous_same_address_returns_same_right(self) -> None:
        barrier = Barrier(2)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(self._request, self.tenant, self.campaign, email, barrier)
                for email in ("anne@example.com", " ANNE@example.com ")
            ]
            results = [future.result(timeout=10) for future in futures]
        self.assertTrue(all(result is not None for result in results))
        self.assertEqual(len({result[0] for result in results if result}), 1)
        self.assertEqual(sum(result[1] for result in results if result), 1)

    def test_simultaneous_confirmations_consume_last_place_once(self) -> None:
        tokens = []
        for email in ("anne@example.com", "noor@example.com"):
            grant, _ = issue_signup_gift(self.tenant, self.campaign.pk, email)
            NewsletterConsent.objects.create(
                tenant=self.tenant,
                email=email,
                status="pending",
                source="gift_signup",
                text_version=NEWSLETTER_TEXT_VERSION,
                requested_at=timezone.now(),
            )
            tokens.append(make_gift_token(self.tenant, grant.pk, purpose="confirm"))
        barrier = Barrier(2)

        def confirm(token: str) -> bool:
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SET lock_timeout = '3s'")
                barrier.wait(timeout=5)
                return confirm_gift_signup(self.tenant, token)
            except GiftCampaignFullError:
                return False
            finally:
                connections.close_all()

        with patch("gifts.services.mail_dispatch._enqueue"):
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(confirm, token) for token in tokens]
                results = [future.result(timeout=10) for future in futures]
        self.assertCountEqual(results, [True, False])
        grants = GiftGrant.objects.filter(tenant=self.tenant)
        self.assertEqual(grants.count(), 2)
        self.assertEqual(grants.filter(confirmed_at__isnull=False).count(), 1)
        consents = NewsletterConsent.objects.filter(tenant=self.tenant)
        self.assertEqual(consents.filter(status="confirmed").count(), 1)
        self.assertEqual(consents.filter(status="pending").count(), 1)
        deliveries = GiftDelivery.objects.filter(tenant=self.tenant)
        self.assertEqual(deliveries.count(), 1)
        self.assertTrue(deliveries.get().delivery_key.startswith("gift:initial:"))

    def test_locked_campaign_does_not_block_other_tenant(self) -> None:
        other = Tenant.objects.create(name="Andere", slug="other", domain="other.test")
        other_campaign = self._campaign(other)
        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                GiftCampaign.objects.select_for_update().get(
                    tenant=self.tenant, pk=self.campaign.pk
                )
                result = pool.submit(self._request, other, other_campaign, "anne@example.com")
                self.assertIsNotNone(result.result(timeout=10))
        self.assertEqual(GiftGrant.objects.filter(tenant=other).count(), 1)
        self.assertFalse(GiftGrant.objects.filter(tenant=self.tenant).exists())

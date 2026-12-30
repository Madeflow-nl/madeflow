"""Uitgifte verandert bestaande rechten nooit en overschrijdt het plafond niet."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

from django.db import transaction
from django.utils import timezone

from core.models import ActivityLog
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from customers.models import NewsletterConsent
from gifts.models import GiftCampaign, GiftGrant
from gifts.services.issuance import (
    GiftIssuanceError,
    confirmed_grant_count,
    issue_signup_gift,
    lock_campaign,
    normalize_gift_email,
    require_issuance_capacity,
)
from products.models import Product


class GiftIssuanceTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(tenant=self.tenant, name="Cadeaubrood")
        self.campaign = GiftCampaign.objects.create(
            tenant=self.tenant,
            product=self.product,
            slug="cadeau",
            name="Cadeau",
            is_active=True,
            issuance_limit=1,
            starts_at=timezone.now(),
            ends_at=timezone.now() + timedelta(days=10),
        )

    def test_new_grant_has_fixed_snapshot_code_and_private_audit(self) -> None:
        grant, created = issue_signup_gift(self.tenant, self.campaign.pk, " ANNE@example.com ")
        self.assertTrue(created)
        self.assertEqual(grant.email, "anne@example.com")
        self.assertEqual(grant.product_id, self.product.pk)
        self.assertEqual(grant.expires_at, grant.issued_at + timedelta(days=90))
        self.assertTrue(grant.code)
        audit = ActivityLog.objects.get(tenant=self.tenant, action="gift_issued")
        self.assertEqual(audit.target_id, grant.pk)
        self.assertNotIn(grant.email, str(audit.changes))
        self.assertNotIn(grant.code, str(audit.changes))
        self.assertFalse(NewsletterConsent.objects.filter(tenant=self.tenant).exists())

    def test_repeat_at_full_paused_campaign_keeps_original_right(self) -> None:
        first, _ = issue_signup_gift(self.tenant, self.campaign.pk, "anne@example.com")
        self.campaign.is_active = False
        self.campaign.product = Product.objects.create(tenant=self.tenant, name="Ander brood")
        self.campaign.save()
        with patch("django.utils.timezone.now", return_value=timezone.now() + timedelta(days=2)):
            again, created = issue_signup_gift(self.tenant, self.campaign.pk, "ANNE@example.com")
        self.assertFalse(created)
        for field in ("pk", "product_id", "code", "issued_at", "expires_at"):
            self.assertEqual(getattr(again, field), getattr(first, field))
        self.assertEqual(
            ActivityLog.objects.filter(tenant=self.tenant, action="gift_issued").count(), 1
        )

    def test_expired_participation_never_receives_another_right(self) -> None:
        first, _ = issue_signup_gift(self.tenant, self.campaign.pk, "anne@example.com")
        with patch("django.utils.timezone.now", return_value=first.expires_at):
            again, created = issue_signup_gift(self.tenant, self.campaign.pk, first.email)
        self.assertFalse(created)
        self.assertEqual(again.pk, first.pk)
        self.assertEqual(again.expires_at, first.expires_at)

    def test_cap_rejects_new_address(self) -> None:
        anne, _ = issue_signup_gift(self.tenant, self.campaign.pk, "anne@example.com")
        GiftGrant.objects.filter(pk=anne.pk).update(confirmed_at=timezone.now())
        with self.assertRaises(GiftIssuanceError):
            issue_signup_gift(self.tenant, self.campaign.pk, "noor@example.com")
        self.assertEqual(GiftGrant.objects.filter(tenant=self.tenant).count(), 1)

    def test_onbevestigde_aanmelding_verbruikt_de_limiet_niet(self) -> None:
        """B9: verzonnen adressen die nooit bevestigen, zetten de campagne niet vol."""
        issue_signup_gift(self.tenant, self.campaign.pk, "nep1@example.com")
        issue_signup_gift(self.tenant, self.campaign.pk, "nep2@example.com")
        echt, created = issue_signup_gift(self.tenant, self.campaign.pk, "echt@example.com")
        self.assertTrue(created)
        self.assertEqual(confirmed_grant_count(self.tenant, self.campaign), 0)

    def test_wrong_tenant_missing_campaign_and_bad_email_fail_closed(self) -> None:
        for tenant, campaign, email in (
            (self.other_tenant, self.campaign.pk, "anne@example.com"),
            (self.tenant, self.campaign.pk + 9999, "anne@example.com"),
            (self.tenant, self.campaign.pk, "not-an-email"),
        ):
            with self.subTest(email=email), self.assertRaises(GiftIssuanceError):
                issue_signup_gift(tenant, campaign, email)
        self.assertFalse(GiftGrant.objects.filter(tenant=self.tenant).exists())

    def test_closed_and_not_started_campaign_reject_new_right(self) -> None:
        for moment in (self.campaign.starts_at - timedelta(seconds=1), self.campaign.ends_at):
            with patch("django.utils.timezone.now", return_value=moment):
                with self.assertRaises(GiftIssuanceError):
                    issue_signup_gift(self.tenant, self.campaign.pk, "anne@example.com")
        self.campaign.is_active = False
        self.campaign.save()
        with self.assertRaises(GiftIssuanceError):
            issue_signup_gift(self.tenant, self.campaign.pk, "anne@example.com")

    def test_corrupt_product_tenant_binding_is_rechecked_by_service(self) -> None:
        foreign = Product.objects.create(tenant=self.other_tenant, name="Ander brood")
        GiftCampaign.objects.filter(tenant=self.tenant, pk=self.campaign.pk).update(product=foreign)
        with self.assertRaises(GiftIssuanceError):
            issue_signup_gift(self.tenant, self.campaign.pk, "anne@example.com")
        self.assertFalse(GiftGrant.objects.filter(tenant=self.tenant).exists())

    def test_failed_credentials_roll_back_right_and_capacity(self) -> None:
        with patch("gifts.services.issuance.ensure_code", side_effect=RuntimeError("opslag")):
            with self.assertRaises(RuntimeError):
                issue_signup_gift(self.tenant, self.campaign.pk, "anne@example.com")
        self.assertFalse(GiftGrant.objects.filter(tenant=self.tenant).exists())
        _, created = issue_signup_gift(self.tenant, self.campaign.pk, "noor@example.com")
        self.assertTrue(created)

    def test_outer_rollback_also_removes_audit(self) -> None:
        with self.assertRaises(RuntimeError), transaction.atomic():
            issue_signup_gift(self.tenant, self.campaign.pk, "anne@example.com")
            raise RuntimeError("aanvraag afgebroken")
        self.assertFalse(GiftGrant.objects.filter(tenant=self.tenant).exists())
        self.assertFalse(
            ActivityLog.objects.filter(tenant=self.tenant, action="gift_issued").exists()
        )

    def test_address_helper_rejects_empty_and_oversized_addresses(self) -> None:
        self.assertEqual(normalize_gift_email(" ANNE@example.com "), "anne@example.com")
        for email in ("", " ", "x" * 245 + "@example.com"):
            with self.subTest(email=email), self.assertRaises(GiftIssuanceError):
                normalize_gift_email(email)

    def test_campaign_lock_helper_cannot_return_foreign_campaign(self) -> None:
        with transaction.atomic():
            self.assertEqual(lock_campaign(self.tenant, self.campaign.pk).pk, self.campaign.pk)
            with self.assertRaises(GiftIssuanceError):
                lock_campaign(self.other_tenant, self.campaign.pk)

    def test_capacity_helper_rejects_wrong_tenant_and_inactive_product(self) -> None:
        with transaction.atomic():
            campaign = lock_campaign(self.tenant, self.campaign.pk)
            require_issuance_capacity(self.tenant, campaign)
            with self.assertRaises(GiftIssuanceError):
                require_issuance_capacity(self.other_tenant, campaign)
            self.product.is_active = False
            self.product.save()
            with self.assertRaises(GiftIssuanceError):
                require_issuance_capacity(self.tenant, campaign)

"""Campagneconfiguratie blijft tenantgebonden en zonder impliciete uitgifte."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from core.test_base import TwoTenantTestCase
from gifts.models import GiftCampaign
from products.models import Product


class GiftCampaignTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(tenant=self.tenant, name="Cadeaubrood")
        self.other_product = Product.objects.create(
            tenant=self.other_tenant, name="Ander cadeaubrood"
        )
        self.start = datetime(2026, 10, 1, tzinfo=UTC)

    def campaign(self) -> GiftCampaign:
        return GiftCampaign(
            tenant=self.tenant,
            slug="broodje",
            name="Een broodje als cadeautje",
            product=self.product,
            issuance_limit=100,
            starts_at=self.start,
            ends_at=self.start + timedelta(days=30),
        )

    def test_campaign_defaults_to_disabled_with_ninety_days(self) -> None:
        campaign = self.campaign()
        campaign.save()
        campaign.refresh_from_db()
        self.assertFalse(campaign.is_active)
        self.assertEqual(campaign.validity_days, 90)

    def test_missing_product_or_limit_cannot_be_saved_even_when_disabled(self) -> None:
        for field in ("product", "issuance_limit"):
            with self.subTest(field=field):
                campaign = self.campaign()
                setattr(campaign, field, None)
                with self.assertRaises(ValidationError) as exc:
                    campaign.save()
                self.assertIn(field, exc.exception.message_dict)
        self.assertFalse(GiftCampaign.objects.filter(tenant=self.tenant).exists())

    def test_product_from_another_tenant_cannot_be_saved(self) -> None:
        campaign = self.campaign()
        campaign.product = self.other_product
        with self.assertRaisesMessage(ValidationError, "andere bakkerij"):
            campaign.save()

    def test_same_slug_is_allowed_only_in_independent_tenants(self) -> None:
        self.campaign().save()
        with self.assertRaises(ValidationError):
            self.campaign().save()
        other = self.campaign()
        other.tenant = self.other_tenant
        other.product = self.other_product
        other.save()
        self.assertEqual(GiftCampaign.objects.filter(tenant=self.tenant).count(), 1)
        self.assertEqual(GiftCampaign.objects.filter(tenant=self.other_tenant).count(), 1)

    def test_nonpositive_limit_or_different_validity_is_rejected(self) -> None:
        for field, value in (("issuance_limit", 0), ("issuance_limit", -1), ("validity_days", 91)):
            with self.subTest(field=field, value=value):
                campaign = self.campaign()
                setattr(campaign, field, value)
                with self.assertRaises(ValidationError):
                    campaign.save()

    def test_missing_or_reversed_campaign_window_is_rejected(self) -> None:
        for end in (None, self.start, self.start - timedelta(seconds=1)):
            with self.subTest(end=end):
                campaign = self.campaign()
                campaign.ends_at = end  # type: ignore[assignment]  # Bewust ontbrekende invoer.
                with self.assertRaises(ValidationError):
                    campaign.save()

    def test_database_guards_limit_validity_and_window_on_direct_update(self) -> None:
        campaign = self.campaign()
        campaign.save()
        for changes in (
            {"issuance_limit": 0},
            {"validity_days": 89},
            {"ends_at": self.start},
        ):
            with self.subTest(changes=changes), self.assertRaises(IntegrityError):
                with transaction.atomic():
                    GiftCampaign.objects.filter(tenant=self.tenant, pk=campaign.pk).update(
                        **changes
                    )

    def test_pausing_does_not_delete_or_replace_campaign_product(self) -> None:
        campaign = self.campaign()
        campaign.is_active = True
        campaign.save()
        campaign.is_active = False
        campaign.save(update_fields=["is_active"])
        campaign.refresh_from_db()
        self.assertFalse(campaign.is_active)
        self.assertEqual(campaign.product_id, self.product.pk)

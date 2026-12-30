"""Een deelname is één eigen recht, één uitgaande doorgave en hoogstens één order."""

from __future__ import annotations

from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from gifts.models import GiftCampaign, GiftGrant
from orders.models import Order
from products.models import Product


class GiftGrantTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(tenant=self.tenant, name="Cadeaubrood")
        self.campaign = GiftCampaign.objects.create(
            tenant=self.tenant,
            slug="broodje",
            name="Cadeau",
            product=self.product,
            issuance_limit=100,
            starts_at=timezone.now(),
            ends_at=timezone.now() + timedelta(days=30),
        )

    def grant(self, email: str = "anne@example.com") -> GiftGrant:
        return GiftGrant(
            tenant=self.tenant,
            campaign=self.campaign,
            email=email,
            product=self.product,
            issued_at=timezone.now(),
            expires_at=timezone.now() + timedelta(days=90),
        )

    def test_address_is_normalized_and_unique_per_campaign(self) -> None:
        grant = self.grant(" Anne@Example.COM ")
        grant.save()
        self.assertEqual(grant.email, "anne@example.com")
        with self.assertRaises(ValidationError):
            self.grant().save()
        other = self.grant("noor@example.com")
        other.save()
        with self.assertRaises(IntegrityError), transaction.atomic():
            GiftGrant.objects.filter(tenant=self.tenant, pk=other.pk).update(
                email="ANNE@example.com"
            )

    def test_same_address_in_another_campaign_is_independent(self) -> None:
        self.grant().save()
        other_campaign = GiftCampaign.objects.get(tenant=self.tenant, pk=self.campaign.pk)
        other_campaign.pk = None
        other_campaign.slug = "later"
        other_campaign.save()
        grant = self.grant()
        grant.campaign = other_campaign
        grant.save()
        self.assertEqual(GiftGrant.objects.filter(tenant=self.tenant).count(), 2)

    def test_unknown_foreign_keys_are_validation_errors(self) -> None:
        for field in ("campaign_id", "product_id", "referred_by_id", "order_id"):
            with self.subTest(field=field):
                grant = self.grant()
                setattr(grant, field, 987654321)
                with self.assertRaises(ValidationError):
                    grant.save()

    def test_other_tenant_cannot_supply_campaign_product_parent_or_order(self) -> None:
        parent = self.grant("sam@example.com")
        parent.save()
        order = Order.objects.create(
            tenant=self.tenant, customer=self.customer, order_date=timezone.now(), total=0
        )
        other_product = Product.objects.create(tenant=self.other_tenant, name="Ander brood")
        other_campaign = GiftCampaign.objects.create(
            tenant=self.other_tenant,
            slug="broodje",
            name="Ander cadeau",
            product=other_product,
            issuance_limit=10,
            starts_at=timezone.now(),
            ends_at=timezone.now() + timedelta(days=30),
        )
        for field, value in (
            ("campaign", self.campaign),
            ("product", self.product),
            ("referred_by", parent),
            ("order", order),
        ):
            with self.subTest(field=field):
                grant = self.grant()
                grant.tenant = self.other_tenant
                grant.campaign = other_campaign
                grant.product = other_product
                setattr(grant, field, value)
                if field == "referred_by":
                    grant.source = GiftGrant.Source.REFERRAL
                with self.assertRaises(ValidationError):
                    grant.save()
        own = self.grant()
        own.tenant = self.other_tenant
        own.campaign = other_campaign
        own.product = other_product
        own.save()
        self.grant().save()
        self.assertTrue(
            GiftGrant.objects.filter(tenant=self.other_tenant, email=own.email).exists()
        )

    def test_each_participant_can_give_once_without_losing_own_right(self) -> None:
        sam = self.grant("sam@example.com")
        sam.save()
        anne = self.grant()
        anne.referred_by = sam
        anne.source = GiftGrant.Source.REFERRAL
        anne.save()
        second = self.grant("noor@example.com")
        second.referred_by = sam
        second.source = GiftGrant.Source.REFERRAL
        with self.assertRaises(ValidationError):
            second.save()
        second.referred_by = anne
        second.save()
        sam.refresh_from_db()
        self.assertIsNone(sam.order_id)
        self.assertEqual(GiftGrant.objects.filter(tenant=self.tenant).count(), 3)

    def test_database_also_rejects_second_outgoing_referral(self) -> None:
        sam, anne, noor = (
            self.grant("sam@example.com"),
            self.grant(),
            self.grant("noor@example.com"),
        )
        sam.save()
        anne.referred_by, anne.source = sam, GiftGrant.Source.REFERRAL
        anne.save()
        noor.save()
        with self.assertRaises(IntegrityError), transaction.atomic():
            GiftGrant.objects.filter(tenant=self.tenant, pk=noor.pk).update(
                referred_by=sam, source=GiftGrant.Source.REFERRAL
            )

    def test_one_order_cannot_consume_two_rights(self) -> None:
        order = Order.objects.create(
            tenant=self.tenant, customer=self.customer, order_date=timezone.now(), total=0
        )
        anne, noor = self.grant(), self.grant("noor@example.com")
        anne.order = order
        anne.save()
        noor.order = order
        with self.assertRaises(ValidationError):
            noor.save()
        noor.order = None
        noor.save()
        with self.assertRaises(IntegrityError), transaction.atomic():
            GiftGrant.objects.filter(tenant=self.tenant, pk=noor.pk).update(order=order)

    def test_product_change_and_pause_do_not_change_issued_right(self) -> None:
        grant = self.grant()
        grant.save()
        original_expiry = grant.expires_at
        self.campaign.product = Product.objects.create(tenant=self.tenant, name="Nieuw brood")
        self.campaign.is_active = False
        self.campaign.save()
        grant.refresh_from_db()
        self.assertEqual(grant.product_id, self.product.pk)
        self.assertEqual(grant.expires_at, original_expiry)

    def test_expiry_is_exactly_ninety_days_and_cannot_be_extended(self) -> None:
        grant = self.grant()
        grant.expires_at += timedelta(seconds=1)
        with self.assertRaises(ValidationError):
            grant.save()
        grant.expires_at -= timedelta(seconds=1)
        grant.save()
        grant.issued_at += timedelta(days=1)
        grant.expires_at += timedelta(days=1)
        with self.assertRaises(ValidationError):
            grant.save()

    def test_existing_order_binding_cannot_be_cleared(self) -> None:
        grant = self.grant()
        grant.order = Order.objects.create(
            tenant=self.tenant, customer=self.customer, order_date=timezone.now(), total=0
        )
        grant.save()
        grant.order = None
        with self.assertRaises(ValidationError):
            grant.save()

    def test_self_referral_and_wrong_source_are_rejected(self) -> None:
        grant = self.grant()
        grant.source = GiftGrant.Source.REFERRAL
        with self.assertRaises(ValidationError):
            grant.save()
        grant.source = GiftGrant.Source.SIGNUP
        grant.save()
        with self.assertRaises(IntegrityError), transaction.atomic():
            GiftGrant.objects.filter(tenant=self.tenant, pk=grant.pk).update(
                referred_by=grant, source=GiftGrant.Source.REFERRAL
            )

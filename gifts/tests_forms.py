"""Buitendeur van het campagnebeheer: tenantgebonden keuzes en activeringsmelding."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.test import override_settings
from django.utils import timezone

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from gifts.forms import GiftCampaignAdminForm
from gifts.models import GiftCampaign
from gifts.tests_services_campaign_admin import ready_settings
from products.models import Product


class GiftCampaignAdminFormTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.email_provider = "postmark"
        self.tenant.sender_domain = "mail.example.com"
        self.tenant.save()
        self.product = Product.objects.create(tenant=self.tenant, name="Cadeaubrood")
        self.other_product = Product.objects.create(tenant=self.other_tenant, name="Vreemd")
        self.campaign = GiftCampaign.objects.create(
            tenant=self.tenant,
            slug="broodje",
            name="Broodje",
            product=self.product,
            issuance_limit=10,
            starts_at=timezone.now(),
            ends_at=timezone.now() + timedelta(days=10),
        )

    def data(self, **overrides: Any) -> dict[str, Any]:
        now = timezone.now()
        data: dict[str, Any] = {
            "name": "Broodje",
            "slug": "broodje",
            "product": self.product.pk,
            "issuance_limit": 10,
            "starts_at": now.strftime("%Y-%m-%d %H:%M:%S"),
            "ends_at": (now + timedelta(days=10)).strftime("%Y-%m-%d %H:%M:%S"),
        }
        data.update(overrides)
        return data

    def test_product_choices_are_limited_to_the_tenant(self) -> None:
        form = GiftCampaignAdminForm(instance=self.campaign, tenant=self.tenant)
        products = list(form.fields["product"].queryset)  # type: ignore[attr-defined]
        self.assertEqual(products, [self.product])
        form = GiftCampaignAdminForm(
            data=self.data(product=self.other_product.pk),
            instance=self.campaign,
            tenant=self.tenant,
        )
        self.assertIn("product", form.errors)

    def test_missing_tenant_or_foreign_campaign_is_refused(self) -> None:
        self.assertFalse(GiftCampaignAdminForm(data=self.data(), instance=self.campaign).is_valid())
        form = GiftCampaignAdminForm(
            data=self.data(), instance=self.campaign, tenant=self.other_tenant
        )
        self.assertFalse(form.is_valid())

    def test_activation_without_configuration_shows_the_reasons(self) -> None:
        form = GiftCampaignAdminForm(
            data=self.data(is_active="on"), instance=self.campaign, tenant=self.tenant
        )
        self.assertFalse(form.is_valid())
        self.assertIn("GIFT_PUBLIC_CAMPAIGNS", str(form.non_field_errors()))
        with override_settings(**ready_settings(self.tenant.pk, self.campaign.pk)):
            form = GiftCampaignAdminForm(
                data=self.data(is_active="on"), instance=self.campaign, tenant=self.tenant
            )
            self.assertTrue(form.is_valid(), form.errors)

    def test_pausing_is_always_allowed(self) -> None:
        form = GiftCampaignAdminForm(data=self.data(), instance=self.campaign, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)

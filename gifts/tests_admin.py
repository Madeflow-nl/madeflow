"""Campagnebeheer in de platform-admin: tenantgebonden, fail-closed en zonder codes."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.contrib.admin.sites import site
from django.contrib.auth import get_user_model
from django.test import RequestFactory, override_settings
from django.urls import reverse
from django.utils import timezone

from core.models import ActivityLog
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from gifts.admin import GiftCampaignAdmin
from gifts.models import GiftCampaign, GiftGrant
from gifts.services.issuance import issue_signup_gift
from gifts.tests_services_campaign_admin import ready_settings
from products.models import Product


class GiftAdminTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.email_provider = "postmark"
        self.tenant.sender_domain = "mail.example.com"
        self.tenant.save()
        self.host = f"backoffice.{self.TENANT_DOMAIN}"
        self.product = Product.objects.create(tenant=self.tenant, name="Cadeaubrood")
        self.campaign = self.make_campaign(self.tenant, self.product, "Broodje")
        other_product = Product.objects.create(tenant=self.other_tenant, name="Vreemd brood")
        self.other_campaign = self.make_campaign(self.other_tenant, other_product, "Vreemd")
        self.admin_user = get_user_model().objects.create_superuser(
            username="platform", email="platform@example.com", password="x"
        )
        self.client.force_login(self.admin_user)

    @staticmethod
    def make_campaign(tenant: Any, product: Product, name: str) -> GiftCampaign:
        return GiftCampaign.objects.create(
            tenant=tenant,
            slug=name.lower(),
            name=name,
            product=product,
            issuance_limit=10,
            starts_at=timezone.now() - timedelta(days=1),
            ends_at=timezone.now() + timedelta(days=10),
        )

    def post_data(self, **overrides: Any) -> dict[str, Any]:
        now = timezone.now()
        data: dict[str, Any] = {
            "name": "Broodje",
            "slug": "broodje",
            "product": self.product.pk,
            "issuance_limit": 10,
            "starts_at_0": now.strftime("%Y-%m-%d"),
            "starts_at_1": "00:00:00",
            "ends_at_0": (now + timedelta(days=10)).strftime("%Y-%m-%d"),
            "ends_at_1": "00:00:00",
        }
        data.update(overrides)
        return data

    def test_changelist_shows_only_campaigns_of_the_host_tenant(self) -> None:
        response = self.client.get(
            reverse("admin:gifts_giftcampaign_changelist"), HTTP_HOST=self.host
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Broodje")
        self.assertNotContains(response, "Vreemd")

    def test_campaign_of_other_tenant_cannot_be_opened_or_changed(self) -> None:
        url = reverse("admin:gifts_giftcampaign_change", args=[self.other_campaign.pk])
        self.assertNotEqual(self.client.get(url, HTTP_HOST=self.host).status_code, 200)
        self.client.post(url, self.post_data(name="Gekaapt"), HTTP_HOST=self.host)
        self.other_campaign.refresh_from_db()
        self.assertEqual(self.other_campaign.name, "Vreemd")

    def test_activation_without_configuration_is_refused_with_visible_reason(self) -> None:
        url = reverse("admin:gifts_giftcampaign_change", args=[self.campaign.pk])
        response = self.client.post(url, self.post_data(is_active="on"), HTTP_HOST=self.host)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "GIFT_PUBLIC_CAMPAIGNS")
        self.campaign.refresh_from_db()
        self.assertFalse(self.campaign.is_active)

    def test_activation_with_configuration_saves_and_logs(self) -> None:
        url = reverse("admin:gifts_giftcampaign_change", args=[self.campaign.pk])
        with override_settings(**ready_settings(self.tenant.pk, self.campaign.pk)):
            response = self.client.post(url, self.post_data(is_active="on"), HTTP_HOST=self.host)
        self.assertEqual(response.status_code, 302)
        self.campaign.refresh_from_db()
        self.assertTrue(self.campaign.is_active)
        self.assertTrue(ActivityLog.objects.filter(action="gift_campaign_activated").exists())

    def test_grants_are_read_only_and_never_show_the_code(self) -> None:
        with override_settings(**ready_settings(self.tenant.pk, self.campaign.pk)):
            self.campaign.is_active = True
            self.campaign.save()
            grant, _ = issue_signup_gift(self.tenant, self.campaign.pk, "lezer@example.com")
        grant = GiftGrant.objects.get(pk=grant.pk)
        url = reverse("admin:gifts_giftgrant_change", args=[grant.pk])
        response = self.client.get(url, HTTP_HOST=self.host)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, grant.code)
        self.assertNotContains(response, grant.code_digest)
        self.assertNotContains(response, 'name="_save"')
        response = self.client.get(reverse("admin:gifts_giftgrant_add"), HTTP_HOST=self.host)
        self.assertEqual(response.status_code, 403)

    def test_issued_counts_only_confirmed_grants_like_the_limit(self) -> None:
        with override_settings(**ready_settings(self.tenant.pk, self.campaign.pk)):
            self.campaign.is_active = True
            self.campaign.save()
            bevestigd, _ = issue_signup_gift(self.tenant, self.campaign.pk, "ja@example.com")
            issue_signup_gift(self.tenant, self.campaign.pk, "nog-niet@example.com")
        GiftGrant.objects.filter(pk=bevestigd.pk).update(confirmed_at=timezone.now())
        GiftGrant.objects.exclude(pk=bevestigd.pk).update(confirmed_at=None)
        admin_obj = site._registry[GiftCampaign]
        assert isinstance(admin_obj, GiftCampaignAdmin)
        request = RequestFactory().get("/", HTTP_HOST=self.host)
        request.user = self.admin_user
        request.tenant = self.tenant  # type: ignore[attr-defined]
        campaign = admin_obj.get_queryset(request).get(pk=self.campaign.pk)
        self.assertEqual(admin_obj.issued(campaign), 1)

    def test_without_tenant_the_admin_sees_and_adds_nothing(self) -> None:
        request = RequestFactory().get("/admin/")
        request.user = self.admin_user
        request.tenant = None  # type: ignore[attr-defined]
        campaign_admin = site._registry[GiftCampaign]
        grant_admin = site._registry[GiftGrant]
        self.assertFalse(campaign_admin.get_queryset(request).exists())
        self.assertFalse(grant_admin.get_queryset(request).exists())
        self.assertFalse(campaign_admin.has_add_permission(request))
        self.assertFalse(campaign_admin.has_change_permission(request, self.campaign))
        self.assertFalse(campaign_admin.has_delete_permission(request, self.campaign))

    def test_non_superuser_staff_cannot_open_campaign_admin(self) -> None:
        self.client.force_login(self.user)
        response = self.client.get(
            reverse("admin:gifts_giftcampaign_changelist"), HTTP_HOST=self.host
        )
        self.assertNotEqual(response.status_code, 200)

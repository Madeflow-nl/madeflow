"""Campagnebeheer: activeren vraagt complete config; pauze houdt rechten intact."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.core.exceptions import ValidationError
from django.test import override_settings
from django.utils import timezone

from core.models import ActivityLog
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from gifts.models import GiftCampaign, GiftGrant
from gifts.services.campaign_admin import campaign_activation_problems, save_campaign
from gifts.services.credentials import lookup_code
from gifts.services.issuance import GiftIssuanceError, issue_signup_gift
from products.models import Product


def ready_settings(tenant_id: int, campaign_id: int) -> dict[str, Any]:
    return {
        "GIFT_PUBLIC_CAMPAIGNS": {
            "bestellen.example.nl": {
                "tenant_id": tenant_id,
                "campaign_id": campaign_id,
                "origins": ["https://www.example.nl"],
            }
        },
        "NEWSLETTER_BROADCAST_ROUTES": {
            str(tenant_id): {
                "provider": "postmark",
                "stream": "newsletter",
                "sender_domain": "mail.example.com",
                "server_id": 123,
            }
        },
        "POSTMARK_SERVER_TOKEN": "test-only",
    }


class CampaignAdminServiceTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.email_provider = "postmark"
        self.tenant.sender_domain = "mail.example.com"
        self.tenant.save()
        self.product = Product.objects.create(tenant=self.tenant, name="Cadeaubrood")
        self.campaign = GiftCampaign.objects.create(
            tenant=self.tenant,
            slug="broodje",
            name="Een broodje als cadeautje",
            product=self.product,
            issuance_limit=10,
            starts_at=timezone.now() - timedelta(days=1),
            ends_at=timezone.now() + timedelta(days=30),
        )

    def test_campaign_activation_problems_names_every_missing_condition(self) -> None:
        problems = campaign_activation_problems(self.tenant, self.campaign)
        self.assertEqual(len(problems), 2)
        self.assertIn("GIFT_PUBLIC_CAMPAIGNS", problems[0])
        self.assertIn("NEWSLETTER_BROADCAST_ROUTES", problems[1])
        with override_settings(**ready_settings(self.tenant.pk, self.campaign.pk)):
            self.assertEqual(campaign_activation_problems(self.tenant, self.campaign), [])
            self.product.is_active = False
            self.product.save()
            self.assertIn("product", campaign_activation_problems(self.tenant, self.campaign)[0])

    def test_campaign_activation_problems_rejects_other_tenant_and_past_window(self) -> None:
        with override_settings(**ready_settings(self.tenant.pk, self.campaign.pk)):
            self.assertIn(
                "andere bakkerij",
                campaign_activation_problems(self.other_tenant, self.campaign)[0],
            )
            self.campaign.ends_at = timezone.now()
            self.assertIn("einddatum", campaign_activation_problems(self.tenant, self.campaign)[0])
        with override_settings(**ready_settings(self.tenant.pk, self.campaign.pk + 99)):
            self.assertTrue(campaign_activation_problems(self.tenant, self.campaign))

    def test_save_campaign_refuses_incomplete_activation_even_when_called_directly(self) -> None:
        self.campaign.is_active = True
        with self.assertRaises(ValidationError):
            save_campaign(self.tenant, self.campaign, actor=self.user)
        self.campaign.refresh_from_db()
        self.assertFalse(self.campaign.is_active)
        self.assertFalse(ActivityLog.objects.filter(action__startswith="gift_campaign").exists())

    def test_save_campaign_activates_pauses_and_logs_identifiers(self) -> None:
        with override_settings(**ready_settings(self.tenant.pk, self.campaign.pk)):
            self.campaign.is_active = True
            save_campaign(self.tenant, self.campaign, actor=self.user)
            grant, _ = issue_signup_gift(self.tenant, self.campaign.pk, "lezer@example.com")
            self.campaign.is_active = False
            save_campaign(self.tenant, self.campaign, actor=self.user)
            with self.assertRaises(GiftIssuanceError):
                issue_signup_gift(self.tenant, self.campaign.pk, "nieuw@example.com")
        grant.refresh_from_db()
        self.assertEqual(lookup_code(self.tenant, grant.code), grant)
        self.assertEqual(GiftGrant.objects.filter(tenant=self.tenant).count(), 1)
        actions = list(
            ActivityLog.objects.filter(target_type="gift_campaign")
            .order_by("pk")
            .values_list("action", flat=True)
        )
        self.assertEqual(actions, ["gift_campaign_activated", "gift_campaign_paused"])

    def test_save_campaign_cannot_touch_campaign_of_other_tenant(self) -> None:
        self.campaign.name = "Overgenomen"
        with self.assertRaises(ValidationError):
            save_campaign(self.other_tenant, self.campaign, actor=self.other_user)
        self.campaign.refresh_from_db()
        self.assertEqual(self.campaign.name, "Een broodje als cadeautje")

    def test_new_campaign_is_created_disabled_for_the_given_tenant(self) -> None:
        campaign = GiftCampaign(
            slug="tweede",
            name="Tweede",
            product=self.product,
            issuance_limit=5,
            starts_at=timezone.now(),
            ends_at=timezone.now() + timedelta(days=5),
        )
        save_campaign(self.tenant, campaign, actor=self.user)
        self.assertEqual(campaign.tenant_id, self.tenant.pk)
        self.assertFalse(campaign.is_active)
        log = ActivityLog.objects.get(action="gift_campaign_created")
        self.assertEqual(log.target_id, campaign.pk)

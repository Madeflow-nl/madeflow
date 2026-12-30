"""Onbevestigde cadeau-aanmeldingen na 24 uur weg (BakteamROOD okt 2026, B9)."""

from __future__ import annotations

from datetime import timedelta
from io import StringIO

from django.core.management import call_command
from django.utils import timezone

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from gifts.models import GiftCampaign, GiftDelivery, GiftGrant
from gifts.services.issuance import issue_signup_gift
from gifts.services.unconfirmed_cleanup import delete_stale_unconfirmed_grants
from products.models import Product


class UnconfirmedCleanupTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        product = Product.objects.create(tenant=self.tenant, name="Brood")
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
        self.onbevestigd, _ = issue_signup_gift(self.tenant, self.campaign.pk, "nep@example.com")
        GiftDelivery.objects.create(
            tenant=self.tenant,
            grant=self.onbevestigd,
            delivery_key=f"gift:confirm:{self.onbevestigd.pk}",
        )
        self.bevestigd, _ = issue_signup_gift(self.tenant, self.campaign.pk, "echt@example.com")
        GiftGrant.objects.filter(pk=self.bevestigd.pk).update(confirmed_at=timezone.now())

    def test_na_24_uur_onbevestigd_weg_bevestigd_blijft(self) -> None:
        deleted = delete_stale_unconfirmed_grants(self.tenant, timezone.now() + timedelta(hours=25))
        self.assertEqual(deleted, 1)
        self.assertFalse(GiftGrant.objects.filter(pk=self.onbevestigd.pk).exists())
        self.assertTrue(GiftGrant.objects.filter(pk=self.bevestigd.pk).exists())

    def test_binnen_24_uur_blijft_alles(self) -> None:
        deleted = delete_stale_unconfirmed_grants(self.tenant, timezone.now() + timedelta(hours=23))
        self.assertEqual(deleted, 0)
        self.assertEqual(GiftGrant.objects.filter(tenant=self.tenant).count(), 2)

    def test_andere_bakkerij_ongemoeid(self) -> None:
        deleted = delete_stale_unconfirmed_grants(
            self.other_tenant, timezone.now() + timedelta(hours=25)
        )
        self.assertEqual(deleted, 0)
        self.assertTrue(GiftGrant.objects.filter(pk=self.onbevestigd.pk).exists())

    def test_command_draait(self) -> None:
        out = StringIO()
        call_command("cleanup_unconfirmed_gift_grants", stdout=out)
        self.assertIn("onbevestigde cadeau-aanmeldingen verwijderd", out.getvalue())

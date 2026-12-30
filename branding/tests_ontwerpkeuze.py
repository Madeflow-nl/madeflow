"""Tests voor de ontwerpkeuze bij Instellingen > Uitstraling (docs/features/website-stekkerdoos.md).

Vast ligt: alleen een bekend ontwerp wordt bewaard; niet meesturen verandert niets; de keuze
staat er alleen met het website-thema aan.
"""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, TestCase

from branding.forms import UitstralingForm
from branding.models import BrandKit
from core.models import Tenant, TenantStaff
from core.test_utils import delete_all_tenants

User = get_user_model()


class OntwerpkeuzeTest(TestCase):
    def setUp(self) -> None:
        cache.clear()
        self.client = Client()
        User.objects.create_user(username="eigenaar", password="testpass123", is_staff=True)
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            pk=1,
            name="Test Bakkerij",
            slug="test-bakkerij",
            order_prefix="TST",
            domain="test.example.com",
            domain_verified=True,
        )
        self.brandkit = BrandKit.objects.create(tenant=self.tenant, color_accent="#c9a961")
        TenantStaff.objects.create(
            user=User.objects.get(username="eigenaar"),
            tenant=self.tenant,
            role=TenantStaff.ROLE_OWNER,
        )
        self.bo_host = self.tenant.get_backoffice_domain()
        self.client.login(username="eigenaar", password="testpass123")

    def tearDown(self) -> None:
        cache.clear()

    def _post(self, **velden: str) -> None:
        self.client.post("/settings/uitstraling/", velden, HTTP_HOST=self.bo_host)
        self.brandkit.refresh_from_db()

    def test_form_weigert_een_onbekend_ontwerp(self) -> None:
        form = UitstralingForm({"website_ontwerp": "../x"}, tenant=self.tenant)

        self.assertFalse(form.is_valid())
        self.assertIn("website_ontwerp", form.errors)

    def test_atelier_kiezen_wordt_bewaard(self) -> None:
        self._post(color_accent="#c9a961", website_ontwerp="atelier")

        self.assertEqual(self.brandkit.website_ontwerp, "atelier")

    def test_niet_meesturen_verandert_niets(self) -> None:
        self.brandkit.website_ontwerp = "atelier"
        self.brandkit.save()

        self._post(color_accent="#c9a961")

        self.assertEqual(self.brandkit.website_ontwerp, "atelier")

    def test_keuze_alleen_met_het_website_thema(self) -> None:
        url = "/settings/uitstraling/"
        zonder = self.client.get(url, HTTP_HOST=self.bo_host).content.decode()
        self.tenant.website_theme_enabled = True
        self.tenant.save()
        met = self.client.get(url, HTTP_HOST=self.bo_host).content.decode()

        self.assertNotIn('name="website_ontwerp"', zonder)
        self.assertIn('name="website_ontwerp"', met)
        self.assertIn('value="atelier"', met)

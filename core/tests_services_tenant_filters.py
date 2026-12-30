"""Tests voor de tenantcategorie-filters in de kern."""

from __future__ import annotations

from django.conf import settings
from django.test import TestCase

from core.models import Tenant
from core.services import tenant_filters
from core.services.tenant_filters import DEMO_Q, LIVE_FK, LIVE_Q, TRIAL_Q
from core.test_base import vereist_app
from products.models import PriceCategory


class TenantFiltersTests(TestCase):
    def setUp(self) -> None:
        platform = settings.MADEFLOW_DOMAIN
        self.live = Tenant.objects.create(name="Live", slug="live", domain="bakker.example")
        self.sub = Tenant.objects.create(name="Sub", slug="sub", domain=f"sub.{platform}")
        self.leeg = Tenant.objects.create(name="Leeg", slug="leeg", domain="")
        self.demo = Tenant.objects.create(
            name="Demo", slug="demo-x", domain="demo.example", is_demo=True
        )

    def _slugs(self, q: object) -> set[str]:
        return set(Tenant.objects.filter(q).values_list("slug", flat=True))

    def test_categorieen(self) -> None:
        self.assertIn("live", self._slugs(LIVE_Q))
        self.assertTrue({"sub", "leeg", "demo-x"}.isdisjoint(self._slugs(LIVE_Q)))
        self.assertTrue({"sub", "leeg"} <= self._slugs(TRIAL_Q))
        self.assertNotIn("live", self._slugs(TRIAL_Q))
        self.assertEqual(self._slugs(DEMO_Q) & {"live", "sub", "leeg", "demo-x"}, {"demo-x"})

    def test_fk_variant_volgt_tenant(self) -> None:
        for tenant in (self.live, self.sub, self.leeg, self.demo):
            PriceCategory.objects.create(tenant=tenant, slug="x", name="X")
        rows = PriceCategory.objects.filter(LIVE_FK, slug="x")
        slugs = set(rows.values_list("tenant__slug", flat=True))
        self.assertIn("live", slugs)
        self.assertTrue({"sub", "leeg", "demo-x"}.isdisjoint(slugs))

    def test_platformdomein_uit_settings(self) -> None:
        self.assertEqual(tenant_filters._PLATFORM_DOMAIN, settings.MADEFLOW_DOMAIN)

    @vereist_app("platform_admin")
    def test_platform_admin_hergebruikt_kernfilters(self) -> None:
        from platform_admin.services import _filters

        self.assertIs(_filters.LIVE_Q, LIVE_Q)
        self.assertIs(_filters.LIVE_FK, LIVE_FK)

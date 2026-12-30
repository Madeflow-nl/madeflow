"""Tests for Tenant domain methods with domain_verified flag."""

from __future__ import annotations

from django.test import override_settings

from core.models import Tenant
from core.test_base import MadeFlowTestCase


@override_settings(MADEFLOW_DOMAIN="madeflow.nl")
class TenantDomainVerifiedTests(MadeFlowTestCase):
    """Tests that get_shop_domain and get_backoffice_domain respect domain_verified."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.slug = "testbakker"
        self.tenant.save(update_fields=["slug"])

    def test_get_shop_domain_no_domain(self) -> None:
        """Empty domain always returns staging."""
        self.tenant.domain = ""
        self.tenant.domain_verified = False
        self.assertEqual(self.tenant.get_shop_domain(), "testbakker.madeflow.nl")

    def test_get_shop_domain_unverified(self) -> None:
        """Domain set but not verified returns staging."""
        self.tenant.domain = "bakkerij.nl"
        self.tenant.domain_verified = False
        self.assertEqual(self.tenant.get_shop_domain(), "testbakker.madeflow.nl")

    def test_get_shop_domain_verified(self) -> None:
        """Domain set and verified returns custom domain."""
        self.tenant.domain = "bakkerij.nl"
        self.tenant.domain_verified = True
        self.assertEqual(self.tenant.get_shop_domain(), "bakkerij.nl")

    def test_get_shop_domain_verified_module_mode(self) -> None:
        """Verified domain in module mode returns bestellen.domain."""
        self.tenant.domain = "bakkerij.nl"
        self.tenant.domain_verified = True
        self.tenant.hosting_mode = Tenant.HOSTING_MODULE
        self.assertEqual(self.tenant.get_shop_domain(), "bestellen.bakkerij.nl")

    def test_get_backoffice_domain_unverified(self) -> None:
        """Unverified domain returns staging backoffice."""
        self.tenant.domain = "bakkerij.nl"
        self.tenant.domain_verified = False
        self.assertEqual(self.tenant.get_backoffice_domain(), "testbakker-backoffice.madeflow.nl")

    def test_get_backoffice_domain_verified(self) -> None:
        """Verified domain returns custom backoffice domain."""
        self.tenant.domain = "bakkerij.nl"
        self.tenant.domain_verified = True
        self.assertEqual(self.tenant.get_backoffice_domain(), "backoffice.bakkerij.nl")

    def test_get_shop_url_unverified(self) -> None:
        """Shop URL uses staging when unverified."""
        self.tenant.domain = "bakkerij.nl"
        self.tenant.domain_verified = False
        self.assertIn("testbakker.madeflow.nl", self.tenant.get_shop_url())

    def test_get_shop_url_verified(self) -> None:
        """Shop URL uses custom domain when verified."""
        self.tenant.domain = "bakkerij.nl"
        self.tenant.domain_verified = True
        self.assertIn("bakkerij.nl", self.tenant.get_shop_url())

    def test_get_kassa_domain_unverified(self) -> None:
        """Kassa domain valt terug op staging als (nog) niet geverifieerd."""
        self.tenant.domain = "bakkerij.nl"
        self.tenant.domain_verified = False
        self.assertEqual(self.tenant.get_kassa_domain(), "testbakker-kassa.madeflow.nl")

    def test_get_kassa_domain_verified(self) -> None:
        """Kassa domain gebruikt kassa.{domain} zodra geverifieerd."""
        self.tenant.domain = "bakkerij.nl"
        self.tenant.domain_verified = True
        self.assertEqual(self.tenant.get_kassa_domain(), "kassa.bakkerij.nl")

    def test_get_kassa_url_verified(self) -> None:
        """Kassa URL is https + kassa-domein."""
        self.tenant.domain = "bakkerij.nl"
        self.tenant.domain_verified = True
        self.assertEqual(self.tenant.get_kassa_url(), "https://kassa.bakkerij.nl")

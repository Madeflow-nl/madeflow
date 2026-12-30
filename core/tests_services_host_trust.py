"""Tests voor de gedeelde verified-host bron (host_trust, COMMIT_5)."""

from __future__ import annotations

from django.test import TestCase, override_settings

from core.models import Tenant
from core.services.host_trust import (
    invalidate_verified_hosts_cache,
    is_csrf_trusted_host,
    is_verified_tenant_host,
    verified_tenant_hosts,
)


class HostTrustHelperTests(TestCase):
    """`is_verified_tenant_host` / `is_csrf_trusted_host`: fail-closed op domain_verified."""

    def setUp(self) -> None:
        invalidate_verified_hosts_cache()
        self.addCleanup(invalidate_verified_hosts_cache)

    def _tenant(self, slug: str, domain: str, *, verified: bool, module: bool = False) -> Tenant:
        return Tenant.objects.create(
            name=slug,
            slug=slug,
            domain=domain,
            domain_verified=verified,
            hosting_mode=Tenant.HOSTING_MODULE if module else Tenant.HOSTING_FULL,
        )

    def test_verified_full_domain_hosts(self) -> None:
        self._tenant("aar", "goudenaar.nl", verified=True)
        self.assertTrue(is_verified_tenant_host("goudenaar.nl"))
        self.assertTrue(is_verified_tenant_host("backoffice.goudenaar.nl"))
        self.assertTrue(is_verified_tenant_host("kassa.goudenaar.nl"))
        # Full-mode registreert het kale domein, niet bestellen.*
        self.assertFalse(is_verified_tenant_host("bestellen.goudenaar.nl"))

    def test_verified_module_uses_bestellen(self) -> None:
        self._tenant("aar", "goudenaar.nl", verified=True, module=True)
        self.assertTrue(is_verified_tenant_host("bestellen.goudenaar.nl"))
        # Module-mode registreert het kale domein NIET als shop-host
        self.assertFalse(is_verified_tenant_host("goudenaar.nl"))

    def test_unverified_domain_not_trusted(self) -> None:
        self._tenant("aar", "goudenaar.nl", verified=False)
        self.assertFalse(is_verified_tenant_host("goudenaar.nl"))
        self.assertFalse(is_verified_tenant_host("kassa.goudenaar.nl"))

    def test_host_with_port_is_stripped(self) -> None:
        self._tenant("aar", "goudenaar.nl", verified=True)
        self.assertTrue(is_verified_tenant_host("goudenaar.nl:443"))

    @override_settings(STATIC_ALLOWED_HOSTS=["testserver", ".madeflow.nl"])
    def test_csrf_trusted_static_hosts(self) -> None:
        self.assertTrue(is_csrf_trusted_host("testserver"))
        self.assertTrue(is_csrf_trusted_host("korenschoof.madeflow.nl"))  # *.madeflow.nl wildcard

    @override_settings(STATIC_ALLOWED_HOSTS=["testserver", ".madeflow.nl"])
    def test_csrf_trusted_verified_domain(self) -> None:
        self._tenant("aar", "goudenaar.nl", verified=True)
        self.assertTrue(is_csrf_trusted_host("goudenaar.nl"))

    @override_settings(STATIC_ALLOWED_HOSTS=["testserver", ".madeflow.nl"])
    def test_csrf_untrusted_unknown_and_unverified(self) -> None:
        self._tenant("aar", "goudenaar.nl", verified=False)
        self.assertFalse(is_csrf_trusted_host("evil.com"))
        self.assertFalse(is_csrf_trusted_host("goudenaar.nl"))  # niet geverifieerd

    def test_cache_invalidation_reflects_new_verification(self) -> None:
        tenant = self._tenant("aar", "goudenaar.nl", verified=False)
        self.assertEqual(verified_tenant_hosts(), frozenset())
        # Zonder invalidatie blijft de set gecachet (binnen TTL)
        tenant.domain_verified = True
        tenant.save(update_fields=["domain_verified"])
        self.assertEqual(verified_tenant_hosts(), frozenset())
        invalidate_verified_hosts_cache()
        self.assertIn("goudenaar.nl", verified_tenant_hosts())

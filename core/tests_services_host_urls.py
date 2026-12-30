"""Tests voor core.services.host_urls.kassa_url_for_tenant (COMMIT_6a)."""

from __future__ import annotations

from core.services.host_urls import kassa_url_for_tenant
from core.test_base import MadeFlowTestCase


class KassaUrlForTenantTests(MadeFlowTestCase):
    def test_verified_custom_domein(self) -> None:
        self.tenant.domain = "debakker.nl"
        self.tenant.domain_verified = True
        self.tenant.save(update_fields=["domain", "domain_verified"])
        self.assertEqual(kassa_url_for_tenant(self.tenant), "https://kassa.debakker.nl")

    def test_staging_zonder_domein(self) -> None:
        self.tenant.domain = ""
        self.tenant.domain_verified = False
        self.tenant.save(update_fields=["domain", "domain_verified"])
        self.assertEqual(
            kassa_url_for_tenant(self.tenant),
            f"https://{self.tenant.slug}-kassa.madeflow.nl",
        )

    def test_onverified_domein_valt_terug_op_staging(self) -> None:
        # Een ingevuld maar niet-geverifieerd domein gebruikt de staging-host.
        self.tenant.domain = "debakker.nl"
        self.tenant.domain_verified = False
        self.tenant.save(update_fields=["domain", "domain_verified"])
        self.assertEqual(
            kassa_url_for_tenant(self.tenant),
            f"https://{self.tenant.slug}-kassa.madeflow.nl",
        )

"""Model-tests voor de Lightspeed-koppeling: secrets, defaults, uniciteit, tenant-isolatie."""

from __future__ import annotations

from django.db import IntegrityError, transaction

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from integrations.models import (
    LightspeedConfig,
    LightspeedProductLink,
    LightspeedSyncLog,
)
from products.models import Product


class LightspeedConfigModelTest(MadeFlowTestCase):
    def test_defaults(self) -> None:
        cfg = LightspeedConfig.objects.create(tenant=self.tenant)
        self.assertFalse(cfg.is_active)
        self.assertTrue(cfg.sync_products)
        self.assertEqual(cfg.oauth_status, "")
        self.assertEqual(cfg.oauth_credentials, {})
        self.assertEqual(cfg.tax_rate_mapping, {})
        self.assertEqual(cfg.tax_mode, "")

    def test_secret_roundtrip(self) -> None:
        cfg = LightspeedConfig.objects.create(tenant=self.tenant)
        cfg.set_secret("access_token", "geheim-123")
        # Versleuteld opgeslagen (enc::-prefix), niet plat leesbaar.
        self.assertTrue(cfg.oauth_credentials["access_token"].startswith("enc::"))
        self.assertNotIn("geheim-123", cfg.oauth_credentials["access_token"])
        # Leest weer leesbaar terug.
        self.assertEqual(cfg.get_secret("access_token"), "geheim-123")
        # Ontbrekend secret = "" (fail-closed), geen crash.
        self.assertEqual(cfg.get_secret("refresh_token"), "")

    def test_str(self) -> None:
        cfg = LightspeedConfig.objects.create(tenant=self.tenant, is_active=True)
        self.assertIn(self.tenant.name, str(cfg))
        self.assertIn("actief", str(cfg))


class LightspeedProductLinkModelTest(MadeFlowTestCase):
    def _make_product(self, name: str = "Brood") -> Product:
        return Product.objects.create(
            name=name,
            ingredients_text="meel, water, zout",
            allergens=[],
            tenant=self.tenant,
        )

    def test_defaults(self) -> None:
        link = LightspeedProductLink.objects.create(
            tenant=self.tenant, product=self._make_product()
        )
        self.assertEqual(link.sync_status, "pending")
        self.assertEqual(link.lightspeed_product_id, "")
        self.assertEqual(link.last_pushed_hash, "")

    def test_one_link_per_product(self) -> None:
        product = self._make_product()
        LightspeedProductLink.objects.create(tenant=self.tenant, product=product)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                LightspeedProductLink.objects.create(tenant=self.tenant, product=product)


class LightspeedTenantIsolationTest(MadeFlowTestCase):
    def _other_tenant(self) -> Tenant:
        return Tenant.objects.create(name="Andere Bakker", slug="andere", domain="andere.nl")

    def test_config_scoped_per_tenant(self) -> None:
        other = self._other_tenant()
        LightspeedConfig.objects.create(tenant=self.tenant)
        LightspeedConfig.objects.create(tenant=other)
        mine = LightspeedConfig.objects.for_tenant(self.tenant)
        theirs = LightspeedConfig.objects.for_tenant(other)
        self.assertEqual(mine.count(), 1)
        self.assertEqual(theirs.count(), 1)
        self.assertNotEqual(mine.first().tenant_id, theirs.first().tenant_id)

    def test_sync_log_scoped_per_tenant(self) -> None:
        other = self._other_tenant()
        LightspeedSyncLog.objects.create(tenant=self.tenant, record_id="1", status="synced")
        LightspeedSyncLog.objects.create(tenant=other, record_id="2", status="failed")
        self.assertEqual(LightspeedSyncLog.objects.for_tenant(self.tenant).count(), 1)
        self.assertEqual(LightspeedSyncLog.objects.for_tenant(other).count(), 1)

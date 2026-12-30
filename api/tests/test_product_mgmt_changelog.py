"""Auto-gesplitst uit api/tests_product_api.py (3.2.4b, 2026-05-03)."""

from __future__ import annotations

from api.tests._base import ProductAPITestBase, _url
from products.models import (
    Product,
    ProductChangeLog,
)


class ProductChangelogAPITest(ProductAPITestBase):
    """Test changelog endpoint."""

    def test_changelog_returns_entries(self) -> None:
        """GET changelog returns audit trail."""
        product = Product.objects.create(name="Changelog Test", sku="CL-001", tenant=self.tenant)
        ProductChangeLog.objects.create(product=product, action="created", user=self.user)
        ProductChangeLog.objects.create(product=product, action="updated", user=self.user)

        data = self.api.get(_url(product.pk, "changelog")).json()
        self.assertEqual(len(data), 2)

    def test_changelog_max_50(self) -> None:
        """Changelog limited to 50 entries."""
        product = Product.objects.create(name="Many Logs", sku="ML-001", tenant=self.tenant)
        for _i in range(60):
            ProductChangeLog.objects.create(product=product, action="updated")

        data = self.api.get(_url(product.pk, "changelog")).json()
        self.assertEqual(len(data), 50)

    def test_hide_from_webshop_change_is_logged(self) -> None:
        """tracked_fields logt de alleen-kassa-vlag bij een PATCH (COMMIT_4)."""
        product = Product.objects.create(
            name="Balie", sku="BAL-1", tenant=self.tenant, hide_from_webshop=False
        )
        resp = self.api.patch(_url(product.pk), {"hide_from_webshop": True}, format="json")
        self.assertEqual(resp.status_code, 200)
        log = ProductChangeLog.objects.filter(product=product, action="updated").latest("id")
        self.assertIn("hide_from_webshop", log.changes)

"""Auto-gesplitst uit api/tests_product_api.py (3.2.4b, 2026-05-03)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from api.tests._base import BASE_URL, ProductAPITestBase, _url
from products.models import (
    Product,
    ProductCategory,
    ProductChangeLog,
    ProductOption,
    ProductPrice,
)


class ProductListAPITest(ProductAPITestBase):
    """Test product list endpoint with filters."""

    def test_list_active_products(self) -> None:
        """Default tab returns active, non-archived products."""
        Product.objects.create(name="Active", sku="A-001", tenant=self.tenant)
        Product.objects.create(name="Inactive", sku="I-001", is_active=False, tenant=self.tenant)
        archived = Product.objects.create(name="Archived", sku="AR-001", tenant=self.tenant)
        archived.archive()

        data = self.api.get(_url()).json()
        names = [p["name"] for p in data]
        self.assertIn("Active", names)
        self.assertNotIn("Inactive", names)
        self.assertNotIn("Archived", names)

    def test_list_inactive_products(self) -> None:
        """tab=inactive returns inactive products."""
        Product.objects.create(name="Active", sku="A-001", tenant=self.tenant)
        Product.objects.create(name="Inactive", sku="I-001", is_active=False, tenant=self.tenant)

        data = self.api.get(_url(), {"tab": "inactive"}).json()
        names = [p["name"] for p in data]
        self.assertEqual(names, ["Inactive"])

    def test_list_archived_products(self) -> None:
        """tab=archived returns archived products."""
        Product.objects.create(name="Active", sku="A-001", tenant=self.tenant)
        p = Product.objects.create(name="Archived", sku="AR-001", tenant=self.tenant)
        p.archive()

        data = self.api.get(_url(), {"tab": "archived"}).json()
        names = [p["name"] for p in data]
        self.assertEqual(names, ["Archived"])

    def test_search_by_name(self) -> None:
        """q=spelt filters by name."""
        Product.objects.create(name="Spelt Volkoren", sku="SV-001", tenant=self.tenant)
        Product.objects.create(name="Roggebrood", sku="RG-001", tenant=self.tenant)

        data = self.api.get(_url(), {"q": "spelt"}).json()
        names = [p["name"] for p in data]
        self.assertEqual(names, ["Spelt Volkoren"])

    def test_search_by_sku(self) -> None:
        """q=SV-001 filters by SKU."""
        Product.objects.create(name="Spelt Volkoren", sku="SV-001", tenant=self.tenant)
        Product.objects.create(name="Roggebrood", sku="RG-001", tenant=self.tenant)

        data = self.api.get(_url(), {"q": "SV-001"}).json()
        names = [p["name"] for p in data]
        self.assertEqual(names, ["Spelt Volkoren"])

    def test_list_excludes_child_variants(self) -> None:
        """List only shows parent products, not children."""
        parent = Product.objects.create(name="Zuurdesem", sku="ZD-001", tenant=self.tenant)
        Product.objects.create(
            name="Zuurdesem Heel", sku="ZD-002", parent=parent, tenant=self.tenant
        )

        data = self.api.get(_url()).json()
        names = [p["name"] for p in data]
        self.assertIn("Zuurdesem", names)
        self.assertNotIn("Zuurdesem Heel", names)

    def test_filter_by_category(self) -> None:
        """category=brood filters by category slug."""
        cat = ProductCategory.objects.create(name="Brood", slug="brood", tenant=self.tenant)
        p1 = Product.objects.create(name="Spelt", sku="S-001", tenant=self.tenant)
        p1.categories.add(cat)
        Product.objects.create(name="Taart", sku="T-001", tenant=self.tenant)

        data = self.api.get(_url(), {"category": "brood"}).json()
        names = [p["name"] for p in data]
        self.assertEqual(names, ["Spelt"])


class ProductDetailAPITest(ProductAPITestBase):
    """Test product detail endpoint."""

    def test_detail_includes_nested_data(self) -> None:
        """GET detail returns prices, options, variants, allergen_labels."""
        product = Product.objects.create(
            name="Test",
            sku="T-001",
            allergens=["gluten", "milk"],
            vat_category=self.vat_laag,
            tenant=self.tenant,
        )
        ProductPrice.objects.create(
            product=product, category=self.retail_cat, price=Decimal("6.50")
        )
        ProductOption.objects.create(product=product, name="Gesneden")
        Product.objects.create(
            name="Test Heel", sku="T-002", parent=product, variant_name="Heel", tenant=self.tenant
        )

        data: dict[str, Any] = self.api.get(_url(product.pk)).json()
        self.assertEqual(len(data["prices"]), 1)
        self.assertEqual(len(data["options"]), 1)
        self.assertEqual(len(data["variants"]), 1)
        self.assertIn("Gluten", data["allergen_labels"])
        self.assertIn("Melk", data["allergen_labels"])

    def test_detail_price_per_kg(self) -> None:
        """price_per_kg calculated correctly."""
        product = Product.objects.create(
            name="Test", sku="T-001", weight_grams=500, tenant=self.tenant
        )
        ProductPrice.objects.create(
            product=product, category=self.retail_cat, price=Decimal("5.00")
        )

        data = self.api.get(_url(product.pk)).json()
        self.assertEqual(data["price_per_kg"], "10.00")


class ProductCreateAPITest(ProductAPITestBase):
    """Test product creation."""

    def test_create_product(self) -> None:
        """POST creates product with all fields."""
        resp = self.api.post(
            _url(),
            {
                "name": "Nieuw Brood",
                "description": "Vers gebakken",
                "vat_category": self.vat_laag.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(Product.objects.filter(name="Nieuw Brood").count(), 1)

    def test_create_product_auto_sku(self) -> None:
        """Product without SKU gets auto-generated one."""
        data = self.api.post(
            _url(), {"name": "Auto SKU", "vat_category": self.vat_laag.pk}, format="json"
        ).json()
        self.assertTrue(data["sku"].startswith("SKU-"))

    def test_create_changelog_entry(self) -> None:
        """Creating product logs 'created' in changelog."""
        data = self.api.post(
            _url(), {"name": "Logged", "vat_category": self.vat_laag.pk}, format="json"
        ).json()
        self.assertEqual(
            ProductChangeLog.objects.filter(product_id=data["id"], action="created").count(), 1
        )


class ProductUpdateAPITest(ProductAPITestBase):
    """Test product update."""

    def test_update_product(self) -> None:
        """PATCH updates product fields."""
        product = Product.objects.create(name="Old Name", sku="U-001", tenant=self.tenant)
        resp = self.api.patch(_url(product.pk), {"name": "New Name"}, format="json")
        self.assertEqual(resp.status_code, 200)
        product.refresh_from_db()
        self.assertEqual(product.name, "New Name")

    def test_update_logs_changes(self) -> None:
        """Update with changes creates changelog entry with delta."""
        product = Product.objects.create(name="Old", sku="U-001", tenant=self.tenant)
        self.api.patch(_url(product.pk), {"name": "New"}, format="json")
        log = ProductChangeLog.objects.filter(product=product, action="updated").first()
        self.assertIsNotNone(log)
        assert log is not None
        self.assertIn("name", log.changes)
        self.assertEqual(log.changes["name"]["old"], "Old")
        self.assertEqual(log.changes["name"]["new"], "New")

    def test_update_no_changes_no_log(self) -> None:
        """Update without actual changes creates no changelog entry."""
        product = Product.objects.create(name="Same", sku="U-001", tenant=self.tenant)
        self.api.patch(_url(product.pk), {"name": "Same"}, format="json")
        self.assertEqual(
            ProductChangeLog.objects.filter(product=product, action="updated").count(), 0
        )


class ProductDuplicateAPITest(ProductAPITestBase):
    """Test smart duplicate."""

    def setUp(self) -> None:
        super().setUp()
        self.original = Product.objects.create(
            name="Original",
            sku="O-001",
            vat_category=self.vat_laag,
            tenant=self.tenant,
        )
        ProductPrice.objects.create(
            product=self.original, category=self.retail_cat, price=Decimal("6.50")
        )
        cat = ProductCategory.objects.create(name="Brood", slug="brood", tenant=self.tenant)
        self.original.categories.add(cat)

    def test_duplicate_with_prices(self) -> None:
        """Duplicate with copy_prices=true copies all prices."""
        data = self.api.post(
            _url(self.original.pk, "duplicate"),
            {"copy_prices": True},
            format="json",
        ).json()
        self.assertEqual(ProductPrice.objects.filter(product_id=data["id"]).count(), 1)

    def test_duplicate_without_prices(self) -> None:
        """Duplicate with copy_prices=false creates no prices."""
        data = self.api.post(
            _url(self.original.pk, "duplicate"),
            {"copy_prices": False},
            format="json",
        ).json()
        self.assertEqual(ProductPrice.objects.filter(product_id=data["id"]).count(), 0)

    def test_duplicate_custom_name(self) -> None:
        """Duplicate with custom name uses that name."""
        data = self.api.post(
            _url(self.original.pk, "duplicate"),
            {"name": "Custom Copy"},
            format="json",
        ).json()
        self.assertEqual(data["name"], "Custom Copy")

    def test_duplicate_default_name(self) -> None:
        """Duplicate without name appends '(kopie)'."""
        data = self.api.post(_url(self.original.pk, "duplicate"), {}, format="json").json()
        self.assertEqual(data["name"], "Original (kopie)")

    def test_duplicate_is_standaard_een_concept(self) -> None:
        """Productowner 10 dec 2026, "6b": een kopie staat niet meteen in de webshop of de kassa."""
        Product.objects.filter(pk=self.original.pk).update(is_active=True)
        data = self.api.post(_url(self.original.pk, "duplicate"), {}, format="json").json()
        self.assertFalse(data["is_active"])
        self.assertTrue(Product.objects.get(pk=self.original.pk).is_active)

    def test_duplicate_direct_zichtbaar(self) -> None:
        """Met "direct zichtbaar" in de modal is de kopie meteen actief."""
        data = self.api.post(
            _url(self.original.pk, "duplicate"), {"zichtbaar": True}, format="json"
        ).json()
        self.assertTrue(data["is_active"])

    def test_duplicate_changelog(self) -> None:
        """Duplicate logs source_product_id."""
        data = self.api.post(_url(self.original.pk, "duplicate"), {}, format="json").json()
        log = ProductChangeLog.objects.get(product_id=data["id"], action="duplicated")
        self.assertEqual(log.changes["source_product_id"], self.original.pk)


class ProductArchiveAPITest(ProductAPITestBase):
    """Test archive/restore."""

    def test_archive_product(self) -> None:
        """Archive sets is_archived=True."""
        product = Product.objects.create(name="To Archive", sku="A-001", tenant=self.tenant)
        resp = self.api.post(_url(product.pk, "archive"))
        self.assertEqual(resp.status_code, 200)
        product.refresh_from_db()
        self.assertTrue(product.is_archived)

    def test_archive_cascades_to_variants(self) -> None:
        """Archiving parent archives children."""
        parent = Product.objects.create(name="Parent", sku="P-001", tenant=self.tenant)
        child = Product.objects.create(name="Child", sku="C-001", parent=parent, tenant=self.tenant)
        self.api.post(_url(parent.pk, "archive"))
        child.refresh_from_db()
        self.assertTrue(child.is_archived)

    def test_restore_product(self) -> None:
        """Restore sets is_archived=False."""
        product = Product.objects.create(name="Archived", sku="A-001", tenant=self.tenant)
        product.archive()
        resp = self.api.post(_url(product.pk, "restore"))
        self.assertEqual(resp.status_code, 200)
        product.refresh_from_db()
        self.assertFalse(product.is_archived)

    def test_archive_creates_changelog(self) -> None:
        """Archive creates changelog entry."""
        product = Product.objects.create(name="Log Test", sku="L-001", tenant=self.tenant)
        self.api.post(_url(product.pk, "archive"))
        self.assertEqual(
            ProductChangeLog.objects.filter(product=product, action="archived").count(), 1
        )


class ProductToggleAPITest(ProductAPITestBase):
    """Test quick toggles."""

    def test_toggle_is_active(self) -> None:
        """Toggle flips is_active."""
        product = Product.objects.create(name="Toggle Test", sku="TG-001", tenant=self.tenant)
        self.assertTrue(product.is_active)
        resp = self.api.patch(_url(product.pk, "toggle"), {"field": "is_active"}, format="json")
        self.assertEqual(resp.status_code, 200)
        product.refresh_from_db()
        self.assertFalse(product.is_active)

    def test_toggle_hide_from_webshop(self) -> None:
        """Toggle flipt hide_from_webshop (quickview alleen-kassa-schakelaar)."""
        product = Product.objects.create(
            name="Kassa Toggle", sku="TG-002", tenant=self.tenant, hide_from_webshop=False
        )
        resp = self.api.patch(
            _url(product.pk, "toggle"), {"field": "hide_from_webshop"}, format="json"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["hide_from_webshop"])
        product.refresh_from_db()
        self.assertTrue(product.hide_from_webshop)


class ProductIsNewAPITest(ProductAPITestBase):
    """Test is_new_until via management API."""

    def test_create_with_is_new_until(self) -> None:
        """POST met is_new_until slaat datum op."""
        future = (timezone.localdate() + timedelta(days=30)).isoformat()
        data = self.api.post(
            _url(),
            {"name": "Nieuw Product", "is_new_until": future, "vat_category": self.vat_laag.pk},
            format="json",
        ).json()
        self.assertEqual(data["is_new_until"], future)

    def test_create_without_is_new_until(self) -> None:
        """POST zonder is_new_until → None."""
        data = self.api.post(
            _url(), {"name": "Gewoon Product", "vat_category": self.vat_laag.pk}, format="json"
        ).json()
        self.assertIsNone(data["is_new_until"])

    def test_update_is_new_until_to_null(self) -> None:
        """PATCH is_new_until=null zet veld op None."""
        future = timezone.localdate() + timedelta(days=30)
        product = Product.objects.create(
            name="Toggle Test", sku="TN-001", is_new_until=future, tenant=self.tenant
        )
        self.api.patch(_url(product.pk), {"is_new_until": None}, format="json")
        product.refresh_from_db()
        self.assertIsNone(product.is_new_until)


class ProductAPIAuthTest(TestCase):
    """Test authentication requirement."""

    def test_unauthenticated_returns_403(self) -> None:
        """Unauthenticated request returns 403."""
        client = APIClient()
        resp = client.get(BASE_URL)
        self.assertIn(resp.status_code, [401, 403])

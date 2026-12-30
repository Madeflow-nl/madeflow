"""Tests for the import_seed_data management command."""

from __future__ import annotations

import json
import shutil
import tempfile
from decimal import Decimal
from io import StringIO
from pathlib import Path
from typing import Any

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from branding.models import BrandKit
from core.models import Tenant
from products.models import (
    PriceCategory,
    Product,
    ProductCategory,
    ProductPrice,
    VatCategory,
)

# Minimal seed.json for testing
SEED_DATA: dict[str, Any] = {
    "_meta": {
        "shop_name": "test-bakkerij",
        "scraped_at": "2026-03-10T12:00:00",
        "scraper_version": "1.1",
        "format": "madeflow-seed-v1",
    },
    "branding": {
        "company_name": "Bakkerij Test",
        "address": "Teststraat 1",
        "postcode": "1234 AB",
        "city": "Teststad",
        "phone": "020-1234567",
        "email": "info@test.nl",
        "accent_color": "#8B4513",
        "logo": "branding/logo.png",
        "hero_image": "branding/hero.jpg",
        "tagline": "Test tagline",
    },
    "products": [
        {
            "name": "Volkorenbrood",
            "description": "Ambachtelijk volkoren desembrood",
            "is_active": True,
            "categories": ["Brood", "Desem"],
            "ingredients_text": "tarwebloem, water, zout, desem",
            "allergens": ["gluten"],
            "weight_grams": 800,
            "weight_display": "800g",
            "tags": ["biologisch"],
            "price": "4.95",
            "vat_rate": "9",
            "image": "images/volkorenbrood/1.jpg",
            "extra_images": [],
            "_source_url": "https://bakkerij.nl/product/volkorenbrood",
            "variants": [],
        },
        {
            "name": "Croissant",
            "description": "Roomboter croissant",
            "is_active": True,
            "categories": ["Brood"],
            "ingredients_text": "bloem, roomboter, gist",
            "allergens": ["gluten", "milk"],
            "weight_grams": 80,
            "weight_display": "80g",
            "tags": [],
            "price": "2.50",
            "vat_rate": "9",
            "image": "images/croissant/1.jpg",
            "extra_images": [],
            "variants": [],
        },
        {
            "name": "Appeltaart",
            "description": "Hollandse appeltaart",
            "is_active": True,
            "categories": ["Gebak"],
            "ingredients_text": "bloem, boter, appels, suiker",
            "allergens": ["gluten", "milk", "eggs"],
            "weight_grams": 1200,
            "weight_display": "1.2 kg",
            "tags": [],
            "price": "14.50",
            "vat_rate": "9",
            "image": "",
            "extra_images": [],
            "variants": [],
        },
    ],
}


def _create_test_image() -> bytes:
    """Create a minimal valid JPEG image (1x1 pixel)."""
    import io

    from PIL import Image

    img = Image.new("RGB", (10, 10), color="red")
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    return buf.getvalue()


class ImportSeedDataTestBase(TestCase):
    """Base class that sets up a temp seed_dir, tenant, and seed.json."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant = Tenant.objects.create(
            name="Test Bakkerij",
            slug="test-bakkerij",
            domain="test.bakkerij.nl",
        )
        self.seed_dir = Path(tempfile.mkdtemp())
        self._write_seed(SEED_DATA)
        self._create_images()

    def tearDown(self) -> None:
        shutil.rmtree(self.seed_dir, ignore_errors=True)
        super().tearDown()

    def _write_seed(self, data: dict[str, Any]) -> None:
        """Write seed.json to the temp directory."""
        (self.seed_dir / "seed.json").write_text(json.dumps(data), encoding="utf-8")

    def _create_images(self) -> None:
        """Create test images in the seed directory."""
        image_data = _create_test_image()

        for subdir in ["images/volkorenbrood", "images/croissant", "branding"]:
            (self.seed_dir / subdir).mkdir(parents=True, exist_ok=True)

        (self.seed_dir / "images/volkorenbrood/1.jpg").write_bytes(image_data)
        (self.seed_dir / "images/croissant/1.jpg").write_bytes(image_data)
        (self.seed_dir / "branding/logo.png").write_bytes(image_data)
        (self.seed_dir / "branding/hero.jpg").write_bytes(image_data)

    def _run(self, **extra: Any) -> None:
        """Run the command with default args + extras."""
        call_command(
            "import_seed_data",
            str(self.seed_dir),
            tenant=self.tenant.slug,
            force=True,
            stdout=StringIO(),
            **extra,
        )


@override_settings(DEBUG=True)
class ImportSeedDataBasicTests(ImportSeedDataTestBase):
    """Test basic import functionality."""

    def test_creates_products(self) -> None:
        self._run()
        self.assertEqual(
            Product.objects.filter(tenant=self.tenant).count(),
            3,
        )

    def test_product_fields_correct(self) -> None:
        self._run()
        p = Product.objects.get(tenant=self.tenant, name="Volkorenbrood")
        self.assertEqual(p.description, "Ambachtelijk volkoren desembrood")
        self.assertTrue(p.is_active)
        self.assertEqual(p.ingredients_text, "tarwebloem, water, zout, desem")
        self.assertEqual(p.allergens, ["gluten"])
        self.assertEqual(p.weight_grams, 800)
        self.assertEqual(p.weight_display, "800g")
        self.assertIn("biologisch", p.tags)
        self.assertIn("_imported", p.tags)

    def test_creates_categories(self) -> None:
        self._run()
        cats = ProductCategory.objects.filter(tenant=self.tenant)
        cat_names = set(cats.values_list("name", flat=True))
        self.assertEqual(cat_names, {"Brood", "Desem", "Gebak"})

    def test_product_category_m2m(self) -> None:
        self._run()
        p = Product.objects.get(tenant=self.tenant, name="Volkorenbrood")
        cat_names = set(p.categories.values_list("name", flat=True))
        self.assertEqual(cat_names, {"Brood", "Desem"})

    def test_creates_prices(self) -> None:
        self._run()
        p = Product.objects.get(tenant=self.tenant, name="Volkorenbrood")
        price = ProductPrice.objects.get(product=p, category__slug="retail")
        self.assertEqual(price.price, Decimal("4.95"))

    def test_creates_retail_price_category(self) -> None:
        self._run()
        self.assertTrue(PriceCategory.objects.filter(tenant=self.tenant, slug="retail").exists())

    def test_creates_vat_category(self) -> None:
        self._run()
        self.assertTrue(VatCategory.objects.filter(tenant=self.tenant, slug="laag").exists())

    def test_images_attached(self) -> None:
        self._run()
        p = Product.objects.get(tenant=self.tenant, name="Volkorenbrood")
        self.assertTrue(p.image)
        # Appeltaart has no image path
        p2 = Product.objects.get(tenant=self.tenant, name="Appeltaart")
        self.assertFalse(p2.image)

    def test_sku_auto_generated(self) -> None:
        self._run()
        p = Product.objects.get(tenant=self.tenant, name="Volkorenbrood")
        self.assertTrue(p.sku.startswith("SKU-"))


@override_settings(DEBUG=True)
class ImportSeedDataIdempotentTests(ImportSeedDataTestBase):
    """Test that running twice doesn't create duplicates."""

    def test_idempotent_products(self) -> None:
        self._run()
        self._run()
        self.assertEqual(
            Product.objects.filter(tenant=self.tenant).count(),
            3,
        )

    def test_idempotent_categories(self) -> None:
        self._run()
        self._run()
        self.assertEqual(
            ProductCategory.objects.filter(tenant=self.tenant).count(),
            3,
        )

    def test_idempotent_prices(self) -> None:
        self._run()
        self._run()
        self.assertEqual(
            ProductPrice.objects.filter(product__tenant=self.tenant).count(),
            3,
        )


@override_settings(DEBUG=True)
class ImportSeedDataClearTests(ImportSeedDataTestBase):
    """Test --clear functionality."""

    def test_clear_removes_imported_products(self) -> None:
        self._run()
        self.assertEqual(Product.objects.filter(tenant=self.tenant).count(), 3)
        self._run(clear=True)
        # Clear + re-import: still 3
        self.assertEqual(Product.objects.filter(tenant=self.tenant).count(), 3)

    def test_clear_removes_only_imported(self) -> None:
        """Manually created products should survive --clear."""
        self._run()
        # Create a non-imported product
        vat = VatCategory.objects.get(slug="laag", tenant=self.tenant)
        Product.objects.create(
            tenant=self.tenant,
            name="Handmatig Product",
            vat_category=vat,
            tags=["handmatig"],
        )
        self.assertEqual(Product.objects.filter(tenant=self.tenant).count(), 4)
        self._run(clear=True)
        # 3 re-imported + 1 manual = 4
        self.assertEqual(Product.objects.filter(tenant=self.tenant).count(), 4)
        self.assertTrue(
            Product.objects.filter(tenant=self.tenant, name="Handmatig Product").exists()
        )

    def test_clear_cleans_empty_categories(self) -> None:
        self._run()
        # Gebak category only has Appeltaart
        self._run(clear=True)
        # After clear + re-import, all cats should be back
        self.assertTrue(ProductCategory.objects.filter(tenant=self.tenant, name="Gebak").exists())


@override_settings(DEBUG=True)
class ImportSeedDataErrorTests(ImportSeedDataTestBase):
    """Test error handling."""

    def test_missing_seed_dir(self) -> None:
        with self.assertRaises(CommandError):
            call_command(
                "import_seed_data",
                "/nonexistent/path",
                tenant=self.tenant.slug,
                force=True,
            )

    def test_missing_seed_json(self) -> None:
        (self.seed_dir / "seed.json").unlink()
        with self.assertRaises(CommandError):
            self._run()

    def test_invalid_json(self) -> None:
        (self.seed_dir / "seed.json").write_text("{invalid", encoding="utf-8")
        with self.assertRaises(CommandError):
            self._run()

    def test_missing_tenant(self) -> None:
        with self.assertRaises(CommandError):
            call_command(
                "import_seed_data",
                str(self.seed_dir),
                tenant="nonexistent-slug",
                force=True,
            )

    def test_missing_required_keys(self) -> None:
        self._write_seed({"branding": {}})
        with self.assertRaises(CommandError):
            self._run()

    def test_force_required_without_debug(self) -> None:
        with override_settings(DEBUG=False):
            with self.assertRaises(CommandError):
                call_command(
                    "import_seed_data",
                    str(self.seed_dir),
                    tenant=self.tenant.slug,
                )


@override_settings(DEBUG=True)
class ImportSeedDataAllergenTests(ImportSeedDataTestBase):
    """Test allergen validation."""

    def test_invalid_allergens_filtered_not_blocked(self) -> None:
        """Invalid allergens are removed but product is still created."""
        data = json.loads(json.dumps(SEED_DATA))
        data["products"] = [
            {
                "name": "Test Product",
                "description": "",
                "is_active": True,
                "categories": [],
                "allergens": ["gluten", "INVALID_ALLERGEN"],
                "price": "1.00",
                "vat_rate": "9",
                "variants": [],
            }
        ]
        self._write_seed(data)
        self._run()
        p = Product.objects.get(tenant=self.tenant, name="Test Product")
        self.assertEqual(p.allergens, ["gluten"])


@override_settings(DEBUG=True)
class ImportSeedDataNoPriceTests(ImportSeedDataTestBase):
    """Test products without a price."""

    def test_product_without_price_created(self) -> None:
        data = json.loads(json.dumps(SEED_DATA))
        data["products"] = [
            {
                "name": "Gratis Proefje",
                "description": "",
                "is_active": True,
                "categories": [],
                "allergens": [],
                "variants": [],
            }
        ]
        self._write_seed(data)
        self._run()
        self.assertTrue(Product.objects.filter(tenant=self.tenant, name="Gratis Proefje").exists())
        self.assertEqual(
            ProductPrice.objects.filter(product__name="Gratis Proefje").count(),
            0,
        )


@override_settings(DEBUG=True)
class ImportSeedDataBrandingTests(ImportSeedDataTestBase):
    """Test branding import."""

    def test_accent_color_set(self) -> None:
        self._run()
        bk = BrandKit.objects.get(tenant=self.tenant)
        self.assertEqual(bk.color_accent, "#8B4513")

    def test_tagline_set(self) -> None:
        self._run()
        bk = BrandKit.objects.get(tenant=self.tenant)
        self.assertEqual(bk.tagline, "Test tagline")

    def test_logo_imported(self) -> None:
        self._run()
        bk = BrandKit.objects.get(tenant=self.tenant)
        self.assertTrue(bk.logo)

    def test_hero_image_imported(self) -> None:
        self._run()
        bk = BrandKit.objects.get(tenant=self.tenant)
        self.assertTrue(bk.hero_image)

    def test_invalid_accent_color_ignored(self) -> None:
        data = json.loads(json.dumps(SEED_DATA))
        data["branding"]["accent_color"] = "not-a-color"
        self._write_seed(data)
        self._run()
        bk = BrandKit.objects.get(tenant=self.tenant)
        # Should keep default, not set invalid
        self.assertEqual(bk.color_accent, "#c9a961")


@override_settings(DEBUG=True)
class ImportSeedDataDryRunTests(ImportSeedDataTestBase):
    """Test --dry-run mode."""

    def test_dry_run_creates_nothing(self) -> None:
        self._run(dry_run=True)
        self.assertEqual(Product.objects.filter(tenant=self.tenant).count(), 0)
        self.assertEqual(ProductCategory.objects.filter(tenant=self.tenant).count(), 0)

    def test_dry_run_shows_output(self) -> None:
        out = StringIO()
        call_command(
            "import_seed_data",
            str(self.seed_dir),
            tenant=self.tenant.slug,
            force=True,
            dry_run=True,
            stdout=out,
        )
        output = out.getvalue()
        self.assertIn("DRY RUN", output)
        self.assertIn("Volkorenbrood", output)


@override_settings(DEBUG=True)
class ImportSeedDataVariantTests(ImportSeedDataTestBase):
    """Test variant import."""

    def test_variants_created(self) -> None:
        data = json.loads(json.dumps(SEED_DATA))
        data["products"] = [
            {
                "name": "Brood met varianten",
                "description": "",
                "is_active": True,
                "categories": ["Brood"],
                "allergens": [],
                "price": "3.00",
                "vat_rate": "9",
                "variants": [
                    {
                        "variant_name": "Heel",
                        "price": "3.00",
                        "weight_grams": 800,
                        "available": True,
                    },
                    {
                        "variant_name": "Half",
                        "price": "1.75",
                        "weight_grams": 400,
                        "available": True,
                    },
                ],
            }
        ]
        self._write_seed(data)
        self._run()

        parent = Product.objects.get(tenant=self.tenant, name="Brood met varianten")
        variants = Product.objects.filter(parent=parent)
        self.assertEqual(variants.count(), 2)
        self.assertTrue(variants.filter(variant_name="Heel").exists())
        self.assertTrue(variants.filter(variant_name="Half").exists())

        # Variant prices
        half = variants.get(variant_name="Half")
        price = ProductPrice.objects.get(product=half)
        self.assertEqual(price.price, Decimal("1.75"))


@override_settings(DEBUG=True)
class ImportSeedDataVatRateTests(ImportSeedDataTestBase):
    """Test VAT rate mapping."""

    def test_hoog_vat_rate(self) -> None:
        data = json.loads(json.dumps(SEED_DATA))
        data["products"] = [
            {
                "name": "Cadeau",
                "description": "",
                "is_active": True,
                "categories": [],
                "allergens": [],
                "price": "10.00",
                "vat_rate": "21",
                "variants": [],
            }
        ]
        self._write_seed(data)
        self._run()

        p = Product.objects.get(tenant=self.tenant, name="Cadeau")
        assert p.vat_category is not None
        self.assertEqual(p.vat_category.slug, "hoog")
        self.assertEqual(p.vat_category.rate, Decimal("0.21"))

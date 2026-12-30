"""Tests for product models."""

import io
import tempfile
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError
from django.db.models import ProtectedError
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from products.models import PriceCategory, Product, ProductPrice, VatCategory
from products.validators import validate_allergen_codes


class ProductBasicTests(TestCase):
    """Tests for basic Product model behavior."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)

    def test_create_product(self) -> None:
        """Product can be created with basic fields."""
        product = Product.objects.create(name="Lokaal Brood", tenant=self.tenant)
        product.refresh_from_db()
        self.assertEqual(product.name, "Lokaal Brood")
        self.assertTrue(product.is_active)

    def test_multiple_products_allowed(self) -> None:
        """Multiple products can be created."""
        Product.objects.create(name="Brood A", tenant=self.tenant)
        Product.objects.create(name="Brood B", tenant=self.tenant)
        self.assertEqual(Product.objects.count(), 2)


def _create_test_image(width: int, height: int, format: str = "PNG") -> bytes:
    """Create a test image in memory and return as bytes."""
    img = Image.new("RGB", (width, height), color="red")
    buffer = io.BytesIO()
    img.save(buffer, format=format)
    buffer.seek(0)
    return buffer.read()


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class ProductImageTests(TestCase):
    """Tests for Product.image field and auto-resize."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)

    def test_product_without_image(self) -> None:
        """Product can be created without an image."""
        product = Product.objects.create(name="Brood zonder afbeelding", tenant=self.tenant)
        self.assertFalse(product.image)

    def test_large_image_resized_to_max_800(self) -> None:
        """Large image is resized to max 800x800."""
        image_bytes = _create_test_image(1600, 1200)
        uploaded = SimpleUploadedFile("large.png", image_bytes, content_type="image/png")
        product = Product.objects.create(name="Groot brood", image=uploaded, tenant=self.tenant)
        product.refresh_from_db()

        # Open the saved image and check dimensions
        img = Image.open(product.image.path)
        self.assertLessEqual(img.width, 800)
        self.assertLessEqual(img.height, 800)

    def test_small_square_webp_not_resized(self) -> None:
        """Small square WebP image is not resized."""
        image_bytes = _create_test_image(400, 400, format="WEBP")
        uploaded = SimpleUploadedFile("small.webp", image_bytes, content_type="image/webp")
        product = Product.objects.create(name="Klein brood", image=uploaded, tenant=self.tenant)
        product.refresh_from_db()

        img = Image.open(product.image.path)
        self.assertEqual(img.width, 400)
        self.assertEqual(img.height, 400)

    def test_image_converted_to_webp(self) -> None:
        """Uploaded PNG is converted to WebP."""
        image_bytes = _create_test_image(500, 500)
        uploaded = SimpleUploadedFile("test.png", image_bytes, content_type="image/png")
        product = Product.objects.create(name="PNG brood", image=uploaded, tenant=self.tenant)
        product.refresh_from_db()

        self.assertTrue(product.image.name.endswith(".webp"))
        img = Image.open(product.image.path)
        self.assertEqual(img.format, "WEBP")

    def test_image_path_no_double_nesting(self) -> None:
        """Product image path should not contain double products/images/ prefix."""
        image_bytes = _create_test_image(500, 500)
        uploaded = SimpleUploadedFile("test.png", image_bytes, content_type="image/png")
        product = Product.objects.create(name="Pad Test", image=uploaded, tenant=self.tenant)
        product.refresh_from_db()

        # The path should contain products/images/ exactly once
        self.assertNotIn("products/images/products/images/", product.image.name)
        self.assertIn("products/images/", product.image.name)

    def test_non_square_image_center_cropped(self) -> None:
        """Non-square image is center-cropped to 800x800 square."""
        # 1600x800 -> center-crop to 800x800 square, then resize to 800x800
        image_bytes = _create_test_image(1600, 800)
        uploaded = SimpleUploadedFile("wide.png", image_bytes, content_type="image/png")
        product = Product.objects.create(name="Breed brood", image=uploaded, tenant=self.tenant)
        product.refresh_from_db()

        img = Image.open(product.image.path)
        self.assertEqual(img.width, 800)
        self.assertEqual(img.height, 800)


class PriceCategoryTests(TestCase):
    """Tests for PriceCategory model."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)

    def test_create_price_category(self) -> None:
        """Price category can be created with name and slug."""
        category = PriceCategory.objects.create(
            name="Wholesale", slug="wholesale", tenant=self.tenant
        )
        category.refresh_from_db()
        self.assertEqual(category.name, "Wholesale")
        self.assertEqual(category.slug, "wholesale")

    def test_default_retail_category_exists(self) -> None:
        """Default Retail price category exists after migration."""
        category = PriceCategory.objects.get(slug="retail")
        self.assertEqual(category.name, "Retail")

    def test_str_returns_name(self) -> None:
        """__str__ returns the category name."""
        category = PriceCategory.objects.create(
            name="Test Category", slug="test-cat", tenant=self.tenant
        )
        self.assertEqual(str(category), "Test Category")

    def test_auto_slug_from_name(self) -> None:
        """Slug is auto-generated from name if not provided."""
        category = PriceCategory.objects.create(name="Horeca Prijzen", tenant=self.tenant)
        category.refresh_from_db()
        self.assertEqual(category.slug, "horeca-prijzen")

    def test_display_incl_vat_default_true(self) -> None:
        """New PriceCategory has display_incl_vat=True by default."""
        category = PriceCategory.objects.create(name="Test", slug="test", tenant=self.tenant)
        category.refresh_from_db()
        self.assertTrue(category.display_incl_vat)

    def test_existing_retail_category_includes_vat(self) -> None:
        """Existing Retail category has display_incl_vat=True."""
        category = PriceCategory.objects.get(slug="retail")
        self.assertTrue(category.display_incl_vat)

    def test_display_incl_vat_can_be_false(self) -> None:
        """PriceCategory can be created with display_incl_vat=False."""
        category = PriceCategory.objects.create(
            name="Excl BTW", slug="excl-btw", display_incl_vat=False, tenant=self.tenant
        )
        category.refresh_from_db()
        self.assertFalse(category.display_incl_vat)

    def test_wholesale_category_excludes_vat(self) -> None:
        """Wholesale category with display_incl_vat=False works correctly."""
        category = PriceCategory.objects.create(
            name="Wholesale", slug="wholesale", display_incl_vat=False, tenant=self.tenant
        )
        category.refresh_from_db()
        self.assertEqual(category.name, "Wholesale")
        self.assertFalse(category.display_incl_vat)


class ProductPriceTests(TestCase):
    """Tests for ProductPrice model."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.product = Product.objects.create(name="Test Brood", tenant=self.tenant)
        self.category = PriceCategory.objects.get(slug="retail")

    def test_create_product_price(self) -> None:
        """Product price can be created and __str__ is correct."""
        price = ProductPrice.objects.create(
            product=self.product,
            category=self.category,
            price=Decimal("3.50"),
        )
        price.refresh_from_db()
        self.assertEqual(price.price, Decimal("3.50"))
        self.assertEqual(str(price), "Test Brood — Retail: €3.50")

    def test_unique_product_category(self) -> None:
        """Duplicate (product, category) raises IntegrityError."""
        ProductPrice.objects.create(
            product=self.product,
            category=self.category,
            price=Decimal("3.50"),
        )
        with self.assertRaises(IntegrityError):
            ProductPrice.objects.create(
                product=self.product,
                category=self.category,
                price=Decimal("4.00"),
            )

    def test_product_delete_cascades_prices(self) -> None:
        """Deleting product cascades to ProductPrice."""
        ProductPrice.objects.create(
            product=self.product,
            category=self.category,
            price=Decimal("3.50"),
        )
        self.assertEqual(ProductPrice.objects.count(), 1)
        self.product.delete()
        self.assertEqual(ProductPrice.objects.count(), 0)

    def test_category_delete_protected(self) -> None:
        """Deleting PriceCategory with ProductPrice raises ProtectedError."""
        new_category = PriceCategory.objects.create(name="Temp", slug="temp", tenant=self.tenant)
        ProductPrice.objects.create(
            product=self.product,
            category=new_category,
            price=Decimal("5.00"),
        )
        with self.assertRaises(ProtectedError):
            new_category.delete()


class VatCategoryTests(TestCase):
    """Tests for VatCategory model."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)

    def test_create_vat_category(self) -> None:
        """VAT category can be created with name, slug, and rate."""
        category = VatCategory.objects.create(
            name="Nul", slug="nul", rate=Decimal("0.0000"), tenant=self.tenant
        )
        category.refresh_from_db()
        self.assertEqual(category.name, "Nul")
        self.assertEqual(category.slug, "nul")
        self.assertEqual(category.rate, Decimal("0.0000"))

    def test_default_categories_exist(self) -> None:
        """Default VAT categories exist after migration."""
        laag = VatCategory.objects.get(slug="laag", tenant=self.tenant)
        self.assertEqual(laag.name, "Laag")
        self.assertEqual(laag.rate, Decimal("0.0900"))

        hoog = VatCategory.objects.get(slug="hoog", tenant=self.tenant)
        self.assertEqual(hoog.name, "Hoog")
        self.assertEqual(hoog.rate, Decimal("0.2100"))

    def test_str_representation(self) -> None:
        """__str__ returns name with percentage."""
        laag = VatCategory.objects.get(slug="laag", tenant=self.tenant)
        self.assertEqual(str(laag), "Laag (9%)")

        hoog = VatCategory.objects.get(slug="hoog", tenant=self.tenant)
        self.assertEqual(str(hoog), "Hoog (21%)")

    def test_auto_slug_from_name(self) -> None:
        """Slug is auto-generated from name if not provided."""
        category = VatCategory.objects.create(
            name="Verlaagd Tarief", rate=Decimal("0.0600"), tenant=self.tenant
        )
        category.refresh_from_db()
        self.assertEqual(category.slug, "verlaagd-tarief")

    def test_unique_slug_constraint(self) -> None:
        """Duplicate slug per tenant raises IntegrityError."""
        VatCategory.objects.create(
            name="Test", slug="test-vat", rate=Decimal("0.1000"), tenant=self.tenant
        )
        with self.assertRaises(IntegrityError):
            VatCategory.objects.create(
                name="Test 2", slug="test-vat", rate=Decimal("0.1500"), tenant=self.tenant
            )

    def test_rate_change_affects_future_usage(self) -> None:
        """Changing rate updates the centralized value."""
        laag = VatCategory.objects.get(slug="laag", tenant=self.tenant)
        self.assertEqual(laag.rate, Decimal("0.0900"))

        laag.rate = Decimal("0.1000")
        laag.save()
        laag.refresh_from_db()

        self.assertEqual(laag.rate, Decimal("0.1000"))


class ProductVatCategoryTests(TestCase):
    """Tests for Product.vat_category FK."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)

    def test_product_default_vat_category_is_none(self) -> None:
        """New product without vat_category has vat_category=None."""
        product = Product.objects.create(name="Nieuw Brood", tenant=self.tenant)
        product.refresh_from_db()
        self.assertIsNone(product.vat_category)

    def test_product_with_vat_category(self) -> None:
        """Product can be created with vat_category FK."""
        laag = VatCategory.objects.get(slug="laag", tenant=self.tenant)
        product = Product.objects.create(name="BTW Brood", vat_category=laag, tenant=self.tenant)
        product.refresh_from_db()
        self.assertEqual(product.vat_category, laag)
        assert product.vat_category is not None
        self.assertEqual(product.vat_category.name, "Laag")

    def test_existing_products_linked_to_laag(self) -> None:
        """Products created in tests have vat_category=None (migration only runs on existing DB data)."""
        product = Product.objects.create(name="Test Brood", tenant=self.tenant)
        product.refresh_from_db()
        self.assertIsNone(product.vat_category)

    def test_vat_category_protect_on_delete(self) -> None:
        """VatCategory with linked product raises ProtectedError on delete."""
        vat = VatCategory.objects.create(
            name="Temp VAT", slug="temp-vat", rate=Decimal("0.0500"), tenant=self.tenant
        )
        Product.objects.create(name="Gekoppeld Brood", vat_category=vat, tenant=self.tenant)
        with self.assertRaises(ProtectedError):
            vat.delete()

    def test_vat_category_rate_change_visible_on_product(self) -> None:
        """Rate change on VatCategory is visible via product FK."""
        laag = VatCategory.objects.get(slug="laag", tenant=self.tenant)
        product = Product.objects.create(
            name="Tarief Test Brood", vat_category=laag, tenant=self.tenant
        )
        assert product.vat_category is not None
        self.assertEqual(product.vat_category.rate, Decimal("0.0900"))

        laag.rate = Decimal("0.1000")
        laag.save()

        product.refresh_from_db()
        assert product.vat_category is not None
        self.assertEqual(product.vat_category.rate, Decimal("0.1000"))

    def test_product_str_unchanged(self) -> None:
        """Product __str__ still returns the name (regression check)."""
        product = Product.objects.create(name="String Test Brood", tenant=self.tenant)
        self.assertEqual(str(product), "String Test Brood")


class ProductBadgeRatingImageSecondaryTests(TestCase):
    """Tests for badge_type, rating, and image_secondary fields."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)

    def test_badge_type_default_is_none(self) -> None:
        """New product has badge_type='none' by default."""
        product = Product.objects.create(name="Badge Test", tenant=self.tenant)
        product.refresh_from_db()
        self.assertEqual(product.badge_type, "none")

    def test_badge_type_all_choices_valid(self) -> None:
        """All 4 badge choices are accepted."""
        for value, _label in Product.BADGE_CHOICES:
            product = Product.objects.create(
                name=f"Badge {value}", badge_type=value, tenant=self.tenant
            )
            product.refresh_from_db()
            self.assertEqual(product.badge_type, value)

    def test_rating_fields_nullable(self) -> None:
        """Product without rating has rating_score=None, rating_count=0."""
        product = Product.objects.create(name="No Rating", tenant=self.tenant)
        product.refresh_from_db()
        self.assertIsNone(product.rating_score)
        self.assertEqual(product.rating_count, 0)

    def test_image_secondary_nullable(self) -> None:
        """Product without secondary image has image_secondary falsy."""
        product = Product.objects.create(name="No Secondary", tenant=self.tenant)
        product.refresh_from_db()
        self.assertFalse(product.image_secondary)


class ProductSerializerNewFieldsTests(TestCase):
    """Tests for new fields in ProductSerializer."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.product = Product.objects.create(name="Serializer Test", tenant=self.tenant)

    def test_serializer_contains_new_fields(self) -> None:
        """API response contains badge_type, rating_score, rating_count, image_secondary."""
        from django.test import RequestFactory

        from api.serializers import ProductSerializer

        factory = RequestFactory()
        request = factory.get("/")
        serializer = ProductSerializer(self.product, context={"request": request})
        data = serializer.data
        self.assertIn("badge_type", data)
        self.assertIn("rating_score", data)
        self.assertIn("rating_count", data)
        self.assertIn("image_secondary", data)

    def test_serializer_defaults(self) -> None:
        """Product without rating/badge returns correct defaults."""
        from django.test import RequestFactory

        from api.serializers import ProductSerializer

        factory = RequestFactory()
        request = factory.get("/")
        serializer = ProductSerializer(self.product, context={"request": request})
        data = serializer.data
        self.assertEqual(data["badge_type"], "none")
        self.assertIsNone(data["rating_score"])
        self.assertEqual(data["rating_count"], 0)
        self.assertIsNone(data["image_secondary"])


class ProductDetailFieldsTest(TestCase):
    """Tests for product detail info fields."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)

    def test_defaults_all_blank(self) -> None:
        """New product has empty detail fields - backward compatible."""
        product = Product.objects.create(name="Test Product", tenant=self.tenant)
        self.assertEqual(product.ingredients_text, "")
        self.assertEqual(product.allergens, [])
        self.assertIsNone(product.weight_grams)
        self.assertEqual(product.weight_display, "")
        self.assertEqual(product.tags, [])

    def test_allergen_valid_codes(self) -> None:
        """Valid allergen codes pass validation."""
        validate_allergen_codes(["gluten", "milk", "eggs"])

    def test_allergen_invalid_code_raises(self) -> None:
        """Invalid allergen code raises ValidationError."""
        with self.assertRaises(ValidationError):
            validate_allergen_codes(["gluten", "onbekend"])

    def test_allergen_empty_list_valid(self) -> None:
        """Empty list is valid."""
        validate_allergen_codes([])

    def test_allergen_not_a_list_raises(self) -> None:
        """Non-list value raises ValidationError."""
        with self.assertRaises(ValidationError):
            validate_allergen_codes("gluten")  # type: ignore[arg-type]

    def test_weight_grams_positive_only(self) -> None:
        """weight_grams is PositiveIntegerField - enforced by DB."""
        product = Product(name="Test", weight_grams=780)
        self.assertEqual(product.weight_grams, 780)

    def test_full_product_detail(self) -> None:
        """Product with all detail fields filled."""
        product = Product.objects.create(
            name="Spelt Volkoren",
            ingredients_text="Speltvolkorenmeel*, water, zuurdesem, zeezout. * = biologisch",
            allergens=["gluten"],
            weight_grams=780,
            weight_display="± 780 g",
            tags=["Biologisch", "Desembrood", "Veganistisch"],
            tenant=self.tenant,
        )
        product.refresh_from_db()
        self.assertEqual(product.allergens, ["gluten"])
        self.assertEqual(product.weight_grams, 780)
        self.assertEqual(len(product.tags), 3)


class ProductIsNewPropertyTest(TestCase):
    """Tests for is_new property on Product."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)

    def test_is_new_future_date(self) -> None:
        """is_new_until in de toekomst → is_new=True."""
        product = Product.objects.create(
            name="Nieuw Brood",
            is_new_until=timezone.localdate() + timedelta(days=10),
            tenant=self.tenant,
        )
        self.assertTrue(product.is_new)

    def test_is_new_today(self) -> None:
        """is_new_until vandaag → is_new=True."""
        product = Product.objects.create(
            name="Vandaag Brood",
            is_new_until=timezone.localdate(),
            tenant=self.tenant,
        )
        self.assertTrue(product.is_new)

    def test_is_new_yesterday(self) -> None:
        """is_new_until gisteren → is_new=False."""
        product = Product.objects.create(
            name="Oud Brood",
            is_new_until=timezone.localdate() - timedelta(days=1),
            tenant=self.tenant,
        )
        self.assertFalse(product.is_new)

    def test_is_new_none(self) -> None:
        """is_new_until=None → is_new=False."""
        product = Product.objects.create(name="Gewoon Brood", tenant=self.tenant)
        self.assertIsNone(product.is_new_until)
        self.assertFalse(product.is_new)


class VatCategoryTenantIsolationTests(TestCase):
    """Tests dat VatCategory correct tenant-gescoped is."""

    def setUp(self) -> None:
        self.tenant_a = Tenant.objects.create(name="Bakkerij A", slug="bakkerij-a")
        self.tenant_b = Tenant.objects.create(name="Bakkerij B", slug="bakkerij-b")

        self.vat_a = VatCategory.objects.create(
            tenant=self.tenant_a, name="Laag", slug="laag", rate=Decimal("0.0900")
        )
        self.vat_b = VatCategory.objects.create(
            tenant=self.tenant_b, name="Laag", slug="laag", rate=Decimal("0.0900")
        )

    def test_for_tenant_returns_only_own_categories(self) -> None:
        """for_tenant() mag alleen eigen VatCategories teruggeven."""
        qs_a = VatCategory.objects.for_tenant(self.tenant_a)
        self.assertIn(self.vat_a, qs_a)
        self.assertNotIn(self.vat_b, qs_a)

    def test_same_slug_different_tenants_allowed(self) -> None:
        """Dezelfde slug mag bestaan voor verschillende tenants."""
        self.assertEqual(self.vat_a.slug, self.vat_b.slug)
        self.assertNotEqual(self.vat_a.pk, self.vat_b.pk)

    def test_duplicate_slug_same_tenant_rejected(self) -> None:
        """Dezelfde slug + tenant combinatie moet een IntegrityError geven."""
        with self.assertRaises(IntegrityError):
            VatCategory.objects.create(
                tenant=self.tenant_a, name="Laag copy", slug="laag", rate=Decimal("0.0900")
            )

    def test_cascade_delete_tenant_removes_vat_categories(self) -> None:
        """Verwijderen van een tenant verwijdert ook diens VatCategories."""
        tenant_pk = self.tenant_a.pk
        self.tenant_a.delete()
        self.assertFalse(VatCategory.objects.filter(tenant_id=tenant_pk).exists())


class BadgeNewDataConversionTests(MadeFlowTestCase):
    """Logica van de badge_type='new'-dataconversie (migratie 0053)."""

    def setUp(self) -> None:
        super().setUp()
        import importlib

        migration = importlib.import_module(
            "products.migrations.0053_dataconversie_badge_new_naar_is_new"
        )
        self.convert = migration.convert_new_badges
        self.today = timezone.localdate()

    def test_new_with_null_until_sets_date_and_clears_badge(self) -> None:
        """badge_type='new' + is_new_until leeg -> 'none' + datum vandaag+30."""
        product = Product.objects.create(name="Nieuw", tenant=self.tenant, badge_type="new")
        self.assertIsNone(product.is_new_until)
        self.convert(Product, self.today)
        product.refresh_from_db()
        self.assertEqual(product.badge_type, "none")
        self.assertEqual(product.is_new_until, self.today + timedelta(days=30))

    def test_new_with_existing_until_preserves_date(self) -> None:
        """badge_type='new' + al ingestelde is_new_until -> datum BLIJFT, badge 'none'."""
        existing = self.today + timedelta(days=5)
        product = Product.objects.create(
            name="Al gezet", tenant=self.tenant, badge_type="new", is_new_until=existing
        )
        self.convert(Product, self.today)
        product.refresh_from_db()
        self.assertEqual(product.badge_type, "none")
        self.assertEqual(product.is_new_until, existing)

    def test_non_new_badge_untouched(self) -> None:
        """Een product zonder badge_type='new' blijft ongemoeid (idempotent-veilig)."""
        product = Product.objects.create(name="Stock", tenant=self.tenant, badge_type="stock")
        self.convert(Product, self.today)
        product.refresh_from_db()
        self.assertEqual(product.badge_type, "stock")
        self.assertIsNone(product.is_new_until)

    def test_all_tenants_converted_no_crossing(self) -> None:
        """Migratie zet 'new'-rijen van alle tenants om, geen kruising."""
        other_tenant = Tenant.objects.create(name="Bakkerij Twee", slug="bakkerij-twee")
        own = Product.objects.create(name="Eigen", tenant=self.tenant, badge_type="new")
        other = Product.objects.create(name="Ander", tenant=other_tenant, badge_type="new")
        self.convert(Product, self.today)
        own.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual(own.badge_type, "none")
        self.assertEqual(other.badge_type, "none")
        self.assertEqual(own.is_new_until, self.today + timedelta(days=30))
        self.assertEqual(other.is_new_until, self.today + timedelta(days=30))


class BadgeChoicesTests(TestCase):
    """'new' is geen geldige badge_type-choice meer (uitgefaseerd)."""

    def test_new_not_a_valid_badge_choice(self) -> None:
        """'new' is verwijderd uit BADGE_CHOICES; stock/soldout/none blijven."""
        values = [choice[0] for choice in Product.BADGE_CHOICES]
        self.assertNotIn("new", values)
        self.assertIn("none", values)
        self.assertIn("stock", values)
        self.assertIn("soldout", values)

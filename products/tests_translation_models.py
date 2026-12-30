"""Opslag van voorbereide productvertalingen (COMMIT_31)."""

from __future__ import annotations

from decimal import Decimal

from django.db import IntegrityError, transaction

from core.test_base import TwoTenantTestCase
from core.translation_content import object_source_hash
from products.models import Product, ProductPrice, ProductTranslation


class ProductTranslationModelTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Desem",
            sku="DES-800",
            description="Desembrood van 800 g.",
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("4.50")
        )

    def translation(self, **changes: object) -> ProductTranslation:
        values: dict[str, object] = {
            "tenant": self.tenant,
            "product": self.product,
            "field": "description",
            "language": "en",
            "text": "Sourdough loaf of 800 g.",
            "source_hash": object_source_hash(self.product, "product", "description"),
            "translation_version": 1,
        }
        values.update(changes)
        return ProductTranslation.objects.create(**values)

    def assertRefusedByDatabase(self, **changes: object) -> None:
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.translation(**changes)

    def test_one_record_per_product_field_and_language(self) -> None:
        self.translation()
        self.translation(language="de", text="Sauerteigbrot, 800 g.")
        self.translation(field="short_description", text="Sourdough")
        self.assertRefusedByDatabase(text="Andere tekst")
        self.assertEqual(self.product.translations.count(), 3)

    def test_language_field_and_version_are_checked_by_the_database(self) -> None:
        self.assertRefusedByDatabase(language="nl")
        self.assertRefusedByDatabase(language="es")
        self.assertRefusedByDatabase(field="sku")
        # Productnaam is een eigennaam en blijft letterlijk (COMMIT_42C002).
        self.assertRefusedByDatabase(field="name", source_hash="0" * 64)
        self.assertRefusedByDatabase(field="price")
        self.assertRefusedByDatabase(translation_version=0)
        self.assertFalse(ProductTranslation.objects.exists())

    def test_other_tenant_is_refused_and_scoping_stays_per_tenant(self) -> None:
        with self.assertRaises(ValueError):
            self.translation(tenant=self.other_tenant)
        self.translation()
        self.assertEqual(ProductTranslation.objects.for_tenant(self.tenant).count(), 1)
        self.assertFalse(ProductTranslation.objects.for_tenant(self.other_tenant).exists())

    def test_product_identity_price_and_stock_stay_untouched(self) -> None:
        before = Product.objects.filter(pk=self.product.pk).values().get()
        prices = list(ProductPrice.objects.filter(product=self.product).values_list("price"))
        self.translation()
        self.translation(field="short_description", text="Sourdough.", language="fr")
        self.assertEqual(Product.objects.filter(pk=self.product.pk).values().get(), before)
        self.assertEqual(
            list(ProductPrice.objects.filter(product=self.product).values_list("price")), prices
        )

    def test_deleting_the_product_removes_its_translations(self) -> None:
        self.translation()
        self.product.delete()
        self.assertFalse(ProductTranslation.objects.exists())

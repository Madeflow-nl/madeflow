"""Vertaalde categorie- en optienamen (COMMIT_32)."""

from __future__ import annotations

from decimal import Decimal

from django.db import IntegrityError, transaction

from core.test_base import TwoTenantTestCase
from core.translation_content import (
    PreparedText,
    object_source_hash,
    validate_prepared_text,
)
from products.models import (
    Product,
    ProductCategory,
    ProductCategoryTranslation,
    ProductOption,
    ProductOptionTranslation,
)


class ChoiceTranslationTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.category = ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", slug="brood"
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Desem", vat_category=self.vat_laag
        )
        self.option = ProductOption.objects.create(
            product=self.product, name="Gesneden", price_adjustment=Decimal("0.25")
        )
        self.other_category = ProductCategory.objects.create(
            tenant=self.other_tenant, name="Koek", slug="koek"
        )
        other_product = Product.objects.create(tenant=self.other_tenant, name="Spelt")
        self.other_option = ProductOption.objects.create(product=other_product, name="Heel")

    def category_text(self, **changes: object) -> ProductCategoryTranslation:
        values: dict[str, object] = {
            "tenant": self.tenant,
            "category": self.category,
            "field": "name",
            "language": "en",
            "text": "Bread",
            "source_hash": object_source_hash(self.category, "category", "name"),
            "translation_version": 1,
        }
        values.update(changes)
        return ProductCategoryTranslation.objects.create(**values)

    def option_text(self, **changes: object) -> ProductOptionTranslation:
        values: dict[str, object] = {
            "tenant": self.tenant,
            "option": self.option,
            "field": "name",
            "language": "de",
            "text": "Geschnitten",
            "source_hash": object_source_hash(self.option, "option", "name"),
            "translation_version": 1,
        }
        values.update(changes)
        return ProductOptionTranslation.objects.create(**values)

    def test_category_or_option_of_another_tenant_is_not_usable(self) -> None:
        with self.assertRaises(ValueError):
            self.category_text(category=self.other_category)
        with self.assertRaises(ValueError):
            self.option_text(option=self.other_option)
        with self.assertRaises(ValueError):
            self.option_text(tenant=self.other_tenant)
        self.assertFalse(ProductCategoryTranslation.objects.exists())
        self.assertFalse(ProductOptionTranslation.objects.exists())

    def test_unique_per_source_field_and_language(self) -> None:
        self.category_text()
        self.category_text(language="fr", text="Pain")
        self.option_text()
        for create in (self.category_text, self.option_text):
            with self.subTest(create=create.__name__):
                with self.assertRaises(IntegrityError), transaction.atomic():
                    create(text="Nog een keer")

    def test_database_refuses_dutch_unknown_field_and_version_zero(self) -> None:
        for changes in ({"language": "nl"}, {"field": "slug"}, {"translation_version": 0}):
            with self.subTest(changes=changes):
                with self.assertRaises(IntegrityError), transaction.atomic():
                    self.option_text(**changes)
                with self.assertRaises(IntegrityError), transaction.atomic():
                    self.category_text(**changes)

    def test_deleting_the_source_removes_only_its_translations(self) -> None:
        self.category_text()
        self.option_text()
        self.option.delete()
        self.assertFalse(ProductOptionTranslation.objects.exists())
        self.assertEqual(ProductCategoryTranslation.objects.for_tenant(self.tenant).count(), 1)
        self.product.delete()
        self.category.delete()
        self.assertFalse(ProductCategoryTranslation.objects.exists())

    def test_proper_name_may_stay_identical_to_the_source(self) -> None:
        self.option.name = "Pain de Campagne"
        prepared = PreparedText(
            kind="option",
            field="name",
            language="fr",
            source_hash=object_source_hash(self.option, "option", "name"),
            translation_version=1,
            text="Pain de Campagne",
        )
        result = validate_prepared_text(prepared, current_source=self.option.name)
        saved = self.option_text(language="fr", text=result.text, source_hash=result.source_hash)
        self.assertEqual(saved.text, self.option.name)

    def test_category_hash_belongs_to_a_category_not_an_option(self) -> None:
        self.assertNotEqual(
            object_source_hash(self.category, "category", "name"),
            object_source_hash(self.option, "option", "name"),
        )
        self.category.name = self.option.name
        self.assertNotEqual(
            object_source_hash(self.category, "category", "name"),
            object_source_hash(self.option, "option", "name"),
        )

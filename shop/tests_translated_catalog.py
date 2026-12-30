"""Vertaalde inhoud in de winkelcatalogus-API (COMMIT_42)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.test import Client, override_settings
from django.test.utils import CaptureQueriesContext

from core.test_base import TwoTenantTestCase
from core.translation_content import object_source_hash
from products.models import (
    Product,
    ProductCategory,
    ProductCategoryTranslation,
    ProductOption,
    ProductOptionTranslation,
    ProductPrice,
    ProductTranslation,
)


@override_settings(ALLOWED_HOSTS=["*"])
class TranslatedCatalogTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        cache.clear()
        self.category = ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", slug="brood"
        )
        self.products = [self.make(f"Desem {n}", f"Desembrood nummer {n}.") for n in range(3)]
        self.first = self.products[0]
        self.option = ProductOption.objects.create(product=self.first, name="Gesneden")
        self.translate(
            ProductTranslation, "product", self.first, "description", "Sourdough number 0."
        )
        self.translate(ProductCategoryTranslation, "category", self.category, "name", "Bread")
        self.translate(ProductOptionTranslation, "option", self.option, "name", "Sliced")

    def make(self, name: str, description: str) -> Product:
        product = Product.objects.create(
            tenant=self.tenant,
            name=name,
            description=description,
            is_active=True,
            vat_category=self.vat_laag,
        )
        product.categories.add(self.category)
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("4.50"), is_available=True
        )
        return product

    def translate(self, model: Any, kind: str, source: Any, veld: str, text: str) -> None:
        model.objects.create(
            tenant=self.tenant,
            field=veld,
            language="en",
            text=text,
            translation_version=3,
            source_hash=object_source_hash(source, kind, veld),
            **{kind: source},
        )

    def get(self, path: str, language: str) -> Any:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = client.get(path, HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        return response.json()

    def by_id(self, language: str) -> dict[int, Any]:
        return {row["id"]: row for row in self.get("/api/products/", language)}

    def test_english_catalog_shows_translations_with_language_and_version(self) -> None:
        # Productnaam is een eigennaam: letterlijk zoals getypt (COMMIT_42C002).
        Product.objects.filter(pk=self.first.pk).update(name="Pain aux céréales")
        row = self.by_id("en")[self.first.pk]
        self.assertEqual(row["name"], "Pain aux céréales")
        self.assertNotIn("name", row["text_languages"])
        self.assertEqual(row["description"], "Sourdough number 0.")
        # Leeg kort -> ingekorte lange uitleg, in dezelfde taal en versie.
        self.assertEqual(row["short_description"], "Sourdough number 0.")
        self.assertEqual(row["text_languages"]["description"], {"language": "en", "version": 3})
        self.assertEqual(row["categories"][0]["name"], "Bread")
        self.assertEqual(row["options"][0]["name"], "Sliced")
        self.assertEqual(row["sku"], self.first.sku)
        self.assertEqual(row["price"], self.by_id("nl")[self.first.pk]["price"])

    def test_missing_or_stale_translation_falls_back_to_dutch_marked_as_dutch(self) -> None:
        Product.objects.filter(pk=self.first.pk).update(description="Nu met walnoten.")
        rows = self.by_id("en")
        self.assertEqual(rows[self.first.pk]["description"], "Nu met walnoten.")
        self.assertEqual(
            rows[self.first.pk]["text_languages"]["description"],
            {"language": "nl", "version": None},
        )
        other = rows[self.products[1].pk]
        self.assertEqual(other["name"], "Desem 1")
        self.assertEqual(other["text_languages"]["description"]["language"], "nl")

    def test_dutch_and_nl_only_tenant_are_unchanged(self) -> None:
        row = self.by_id("nl")[self.first.pk]
        self.assertEqual((row["name"], row["description"]), ("Desem 0", "Desembrood nummer 0."))
        self.tenant.language_pack = "nl"
        self.tenant.save(update_fields=["language_pack"])
        cache.clear()
        self.assertEqual(self.by_id("en")[self.first.pk]["name"], "Desem 0")

    def test_categories_endpoint_uses_the_same_translation(self) -> None:
        names = [c["name"] for c in self.get("/api/categories/", "en")["categories"]]
        self.assertEqual(names, ["Bread"])

    def test_query_delta_is_at_most_one_per_model_type_for_the_whole_list(self) -> None:
        def count(language: str) -> int:
            client = Client()
            client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
            with CaptureQueriesContext(connection) as ctx:
                client.get("/api/products/", HTTP_HOST=self.TENANT_DOMAIN)
            return len(ctx.captured_queries)

        dutch = count("nl")
        self.assertLessEqual(count("en") - dutch, 3)
        for n in range(3, 8):
            self.make(f"Extra {n}", "Meer brood.")
        self.assertEqual(count("en") - count("nl"), 3)

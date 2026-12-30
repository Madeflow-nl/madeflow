"""Product-, categorie- en optieteksten in bulk uitlezen (COMMIT_41)."""

from __future__ import annotations

from typing import Any

from core.services.translated_content import ResolvedText
from core.test_base import TwoTenantTestCase
from core.translation_content import object_source_hash
from products.models import (
    Product,
    ProductCategory,
    ProductCategoryTranslation,
    ProductOption,
    ProductOptionTranslation,
    ProductTranslation,
)
from products.services.translated_content import product_texts, toon_vertaald


class ProductTextsTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.products = [
            Product.objects.create(
                tenant=self.tenant,
                name=f"Brood {n}",
                short_description=f"Brood {n} kort",
                description=f"Desem {n}.",
                allergens=["gluten"],
            )
            for n in range(3)
        ]
        self.category = ProductCategory.objects.create(tenant=self.tenant, name="Brood", slug="b")
        self.option = ProductOption.objects.create(product=self.products[0], name="Gesneden")
        for product in self.products:
            self.translate(
                ProductTranslation, product, "product", "short_description", f"Bread {product.pk}"
            )
        self.translate(ProductCategoryTranslation, self.category, "category", "name", "Bread")
        self.translate(ProductOptionTranslation, self.option, "option", "name", "Sliced")

    def translate(
        self, model: Any, source: Any, kind: str, veld: str, text: str, **extra: Any
    ) -> None:
        relation = {"product": "product", "category": "category", "option": "option"}[kind]
        model.objects.create(
            tenant=self.tenant,
            field=veld,
            language=extra.get("language", "en"),
            text=text,
            source_hash=object_source_hash(source, kind, veld),
            translation_version=2,
            **{relation: source},
        )

    def test_one_query_per_model_type_for_a_whole_list(self) -> None:
        with self.assertNumQueries(3):
            texts = product_texts(
                tenant=self.tenant,
                language="en",
                products=self.products,
                categories=[self.category],
                options=[self.option],
            )
        first = self.products[0]
        self.assertEqual(
            texts.products[(first.pk, "short_description")],
            ResolvedText(f"Bread {first.pk}", "en", 2, False),
        )
        self.assertEqual(texts.categories[(self.category.pk, "name")].text, "Bread")
        self.assertEqual(texts.options[(self.option.pk, "name")].text, "Sliced")
        with self.assertNumQueries(0):
            product_texts(tenant=self.tenant, language="nl", products=self.products)

    def test_missing_description_falls_back_to_current_dutch_explicitly(self) -> None:
        texts = product_texts(tenant=self.tenant, language="en", products=self.products[:1])
        description = texts.products[(self.products[0].pk, "description")]
        self.assertEqual(description, ResolvedText("Desem 0.", "nl", None, True))
        # Productnaam is geen vertaalbare tekst en komt hier niet voor (COMMIT_42C002).
        self.assertNotIn((self.products[0].pk, "name"), texts.products)

    def test_allergens_price_and_stock_are_never_replaced_or_emptied(self) -> None:
        texts = product_texts(tenant=self.tenant, language="en", products=self.products)
        self.assertFalse(any(field == "allergens" for _, field in texts.products))
        for product in Product.objects.filter(pk__in=[p.pk for p in self.products]):
            self.assertEqual(product.allergens, ["gluten"])

    def test_display_overlay_marks_dutch_fallback_and_refuses_save(self) -> None:
        first, second = Product.objects.filter(pk__in=[p.pk for p in self.products[:2]]).order_by(
            "pk"
        )
        category = ProductCategory.objects.get(pk=self.category.pk)
        toon_vertaald(
            tenant=self.tenant, language="en", products=[first, second], categories=[category]
        )
        self.assertEqual((first.short_description, category.name), (f"Bread {first.pk}", "Bread"))
        # Productnaam is een eigennaam: blijft letterlijk en zonder NL-markering.
        self.assertEqual(first.name, "Brood 0")
        self.assertEqual(first.description, "Desem 0.")
        self.assertIn("description", first.nl_terugval)  # type: ignore[attr-defined]
        self.assertNotIn("short_description", first.nl_terugval)  # type: ignore[attr-defined]
        for instance in (first, category):
            with self.subTest(model=type(instance).__name__), self.assertRaises(ValueError):
                instance.save()
        self.assertEqual(Product.objects.get(pk=first.pk).short_description, "Brood 0 kort")
        dutch = Product.objects.get(pk=second.pk)
        toon_vertaald(tenant=self.tenant, language="nl", products=[dutch])
        self.assertEqual(dutch.nl_terugval, frozenset())  # type: ignore[attr-defined]
        dutch.save()

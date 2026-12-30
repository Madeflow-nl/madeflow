"""Zoekgegevens per taal in de catalogus-API (COMMIT_46).

De winkelzoeker (`static/js/webshop/winkel-zoeker.js`) zoekt in de API-rijen: naam, categorie
en uitleg. De naam is een eigennaam en blijft letterlijk (COMMIT_42C002), dus de NL-bronnaam
vindt in elke taal hetzelfde product; de uitleg komt vertaald mee. De afbreekpunten volgen
de naam zelf, niet de taal van de bezoeker.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings

from core.test_base import TwoTenantTestCase
from core.translation_content import object_source_hash
from products.models import Product, ProductPrice, ProductTranslation


@override_settings(ALLOWED_HOSTS=["*"])
class TranslatedSearchDataTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        cache.clear()
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Zuurdesemvolkorenbrood",
            short_description="Volkoren desem met zaden.",
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.product,
            category=self.price_category,
            price=Decimal("4.50"),
            is_available=True,
        )
        ProductTranslation.objects.create(
            tenant=self.tenant,
            product=self.product,
            field="short_description",
            language="fr",
            text="Pain complet au levain avec graines.",
            translation_version=1,
            source_hash=object_source_hash(self.product, "product", "short_description"),
        )
        Product.objects.create(tenant=self.other_tenant, name="Zuurdesem elders", is_active=True)

    def rows(self, language: str) -> dict[int, Any]:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = client.get("/api/products/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        return {row["id"]: row for row in response.json()}

    def test_french_rows_carry_literal_name_and_french_explanation(self) -> None:
        fr = self.rows("fr")[self.product.pk]
        nl = self.rows("nl")[self.product.pk]
        self.assertEqual(fr["name"], nl["name"])
        self.assertEqual(fr["short_description"], "Pain complet au levain avec graines.")
        self.assertEqual(fr["sku"], nl["sku"])

    def test_hyphenation_follows_the_name_not_the_visitor_language(self) -> None:
        fr = self.rows("fr")[self.product.pk]
        self.assertEqual(fr["naam_afbreek"], self.rows("nl")[self.product.pk]["naam_afbreek"])
        self.assertIn("­", fr["naam_afbreek"])

    def test_other_tenant_products_are_never_searchable_here(self) -> None:
        names = [row["name"] for row in self.rows("fr").values()]
        self.assertNotIn("Zuurdesem elders", names)

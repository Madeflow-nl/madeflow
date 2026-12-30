"""Query-, cache- en contractregressies van meertaligheid gemeten (COMMIT_92).

Meet tegen de oorspronkelijke NL-baseline, niet tegen een opgehoogde: per pad de exacte
querydelta tussen dezelfde request in het Nederlands en in het Engels, en dat die delta
niet meegroeit met de lijst. Daarnaast: twee tenants delen nooit een vertaling of gecachte
tekst, wisselende taalcookies vervuilen geen cache, een opgeslagen taal blijft na het
intrekken van de vrijgave, en een fout tijdens het renderen laat geen taal achter. De
gemeten cijfers staan ook in docs/features/meertaligheid.md (COMMIT_92).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.test import Client, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone, translation

from core.test_base import TwoTenantTestCase
from core.translation_content import object_source_hash
from notifications.email_queue.render_language import presentatietaal
from notifications.services.communication_context import vastleg_mailcontext
from orders.models import Order
from pages.models import Page, PageSection, PageTranslation
from products.models import (
    Product,
    ProductCategory,
    ProductCategoryTranslation,
    ProductOption,
    ProductPrice,
    ProductTranslation,
)

# Gemeten deltas EN minus NL (COMMIT_92). Wijzigen alleen bewust, met reden in de commit.
CATALOGUS_DELTA = 3  # product, categorie, optie
PAGINA_DELTA = 4  # pagina, blokken, menutitels, huisstijl (items alleen als er items zijn)


@override_settings(ALLOWED_HOSTS=["*"])
class LanguageIsolationTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        for tenant in (self.tenant, self.other_tenant):
            tenant.language_pack = "nl_en_de_fr"
            tenant.save(update_fields=["language_pack"])
        cache.clear()
        self.category = ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", slug="brood"
        )
        self.products = [self.product(f"Desem {n}", f"Desembrood {n}.") for n in range(3)]
        self.translate(self.products[0], "product", "description", "Sourdough 0.")
        self.translate(self.category, "category", "name", "Bread")
        ProductOption.objects.create(product=self.products[0], name="Gesneden")

    def product(self, name: str, description: str, tenant: Any = None) -> Product:
        tenant = tenant or self.tenant
        product = Product.objects.create(
            tenant=tenant,
            name=name,
            description=description,
            is_active=True,
            vat_category=self.vat_laag if tenant == self.tenant else self.other_vat_laag,
        )
        if tenant == self.tenant:
            product.categories.add(self.category)
        ProductPrice.objects.create(
            product=product,
            category=self.price_category if tenant == self.tenant else self.other_price_category,
            price=Decimal("4.50"),
            is_available=True,
        )
        return product

    def translate(self, source: Any, kind: str, veld: str, text: str, tenant: Any = None) -> None:
        model: Any = {
            "product": ProductTranslation,
            "category": ProductCategoryTranslation,
            "page": PageTranslation,
        }[kind]
        model.objects.create(
            tenant=tenant or self.tenant,
            field=veld,
            language="en",
            text=text,
            translation_version=1,
            source_hash=object_source_hash(source, kind, veld),
            **{kind: source},
        )

    def get(self, path: str, language: str, host: str | None = None) -> Any:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = client.get(path, HTTP_HOST=host or self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        return response

    def count(self, path: str, language: str) -> int:
        with CaptureQueriesContext(connection) as ctx:
            self.get(path, language)
        return len(ctx.captured_queries)

    def test_catalogue_delta_is_exact_and_does_not_grow_with_the_list(self) -> None:
        self.count("/api/products/", "nl")
        delta = self.count("/api/products/", "en") - self.count("/api/products/", "nl")
        self.assertEqual(delta, CATALOGUS_DELTA)
        for n in range(3, 9):
            self.product(f"Extra {n}", "Meer brood.")
        grown = self.count("/api/products/", "en") - self.count("/api/products/", "nl")
        self.assertEqual(grown, CATALOGUS_DELTA)

    def test_content_page_delta_is_exact_and_dutch_costs_nothing_on_nl_only(self) -> None:
        page = Page.objects.create(
            tenant=self.tenant, title="Ons verhaal", slug="iso-verhaal", page_type="content"
        )
        PageSection.objects.create(
            tenant=self.tenant, page=page, section_type=PageSection.TYPE_TEKST, heading="Kop"
        )
        self.translate(page, "page", "title", "Our story")
        self.tenant.website_theme_enabled = True
        self.tenant.save(update_fields=["website_theme_enabled"])
        cache.clear()
        path = "/iso-verhaal/"
        self.count(path, "nl")
        self.assertEqual(self.count(path, "en") - self.count(path, "nl"), PAGINA_DELTA)
        self.tenant.language_pack = "nl"
        self.tenant.save(update_fields=["language_pack"])
        cache.clear()
        self.count(path, "nl")  # opwarmen na het legen van de cache
        self.assertEqual(self.count(path, "en") - self.count(path, "nl"), 0)

    def test_cookie_variation_never_poisons_cache_and_keeps_machine_fields(self) -> None:
        dutch = self.get("/api/products/", "nl").json()
        english = self.get("/api/products/", "en").json()
        again = self.get("/api/products/", "nl").json()
        self.assertEqual(dutch, again)
        for nl_row, en_row in zip(dutch, english, strict=True):
            for veld in ("id", "sku", "price", "vat_slug", "is_available", "name"):
                self.assertEqual(nl_row.get(veld), en_row.get(veld), veld)
        self.assertNotEqual(dutch[0]["description"], english[0]["description"])

    def test_two_tenants_never_share_translations_or_cached_text(self) -> None:
        other = self.product("Desem 0", "Desembrood 0.", tenant=self.other_tenant)
        self.translate(other, "product", "description", "Other sourdough.", self.other_tenant)
        ours = {r["id"]: r for r in self.get("/api/products/", "en").json()}
        theirs = {
            r["id"]: r for r in self.get("/api/products/", "en", host=self.OTHER_DOMAIN).json()
        }
        self.assertEqual(ours[self.products[0].pk]["description"], "Sourdough 0.")
        self.assertEqual(theirs[other.pk]["description"], "Other sourdough.")
        self.assertNotIn(other.pk, ours)
        ours_again = {r["id"]: r for r in self.get("/api/products/", "en").json()}
        self.assertEqual(ours, ours_again)

    def test_stored_language_survives_withdrawn_release(self) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            fulfilment_type="pickup",
            order_date=timezone.now(),
            production_date=date(2026, 11, 9),
            total=Decimal("4.50"),
            language="fr",
        )
        self.tenant.language_pack = "nl"
        self.tenant.save(update_fields=["language_pack"])
        context = vastleg_mailcontext(
            tenant=self.tenant,
            event_key=f"iso-{order.pk}",
            recipient="klant@example.com",
            order=order,
        )
        self.assertEqual(context.language, "fr")
        order.refresh_from_db()
        self.assertEqual((order.language, order.total), ("fr", Decimal("4.50")))

    def test_render_exception_leaves_no_language_behind(self) -> None:
        with translation.override("nl"):
            with self.assertRaises(RuntimeError), presentatietaal("fr"):
                self.assertEqual(translation.get_language(), "fr")
                raise RuntimeError("render faalt")
            self.assertEqual(translation.get_language(), "nl")
            with presentatietaal("de"):
                self.assertEqual(translation.get_language(), "de")
            self.assertEqual(translation.get_language(), "nl")

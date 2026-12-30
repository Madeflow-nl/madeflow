"""Tests for product backoffice views."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from django.contrib.auth import get_user_model
from django.test import Client, TestCase

from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from products.models import Product, ProductCategory, ProductCategoryOrder, ProductPrice

User = get_user_model()


class ProductListViewTest(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.user = User.objects.create_user(username="baker", password="pass")
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)

    def test_list_view_loads(self) -> None:
        """GET product list page returns 200."""
        self.client.login(username="baker", password="pass")
        resp = self.client.get("/products/")
        self.assertEqual(resp.status_code, 200)

    def test_list_view_carries_voorraad_flag(self) -> None:
        """Het snelpaneel toont de voorraad-rij alleen als de bakkerij hem aan heeft."""
        self.client.login(username="baker", password="pass")
        self.tenant.voorraad_actief = True
        self.tenant.save(update_fields=["voorraad_actief"])
        resp = self.client.get("/products/")
        self.assertTrue(resp.context["tenant_voorraad_actief"])
        self.assertContains(resp, "voorraad-actief-data")

        self.tenant.voorraad_actief = False
        self.tenant.save(update_fields=["voorraad_actief"])
        resp = self.client.get("/products/")
        self.assertFalse(resp.context["tenant_voorraad_actief"])

    def test_list_view_ophaalpunt_kolom_alleen_als_ophaalpunt_aan(self) -> None:
        """De categorietabel toont de Ophaalpunt-schakelaar alleen bij een actief ophaalpunt."""
        self.client.login(username="baker", password="pass")
        self.tenant.selfservice_pickup_enabled = False
        self.tenant.save(update_fields=["selfservice_pickup_enabled"])
        resp = self.client.get("/products/")
        self.assertNotContains(resp, "hide_products_from_ophaalpunt")

        self.tenant.selfservice_pickup_enabled = True
        self.tenant.save(update_fields=["selfservice_pickup_enabled"])
        resp = self.client.get("/products/")
        self.assertContains(resp, "catToggle(cat, 'hide_products_from_ophaalpunt')")
        # Schakelaars los (1 okt 2026): uit = niet op het ophaalpunt, wel aan de balie; over
        # de webshop zegt deze schakelaar niets meer.
        self.assertContains(resp, "Niet op het ophaalpunt (wel aan de balie)")
        self.assertNotContains(resp, "wel in de webshop")

    def test_list_view_requires_login(self) -> None:
        """Anonymous user redirected to login."""
        resp = self.client.get("/products/")
        self.assertEqual(resp.status_code, 302)


class ProductCreateViewTest(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.user = User.objects.create_user(username="baker", password="pass")
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)

    def test_create_view_loads(self) -> None:
        """GET product create page returns 200."""
        self.client.login(username="baker", password="pass")
        resp = self.client.get("/products/nieuw/")
        self.assertEqual(resp.status_code, 200)

    def test_create_view_context(self) -> None:
        """Context contains categories, price_categories, allergen data."""
        self.client.login(username="baker", password="pass")
        resp = self.client.get("/products/nieuw/")
        self.assertTrue(resp.context["is_new"])
        self.assertIn("categories_data", resp.context)
        self.assertIn("price_categories_data", resp.context)
        self.assertIn("vat_categories_data", resp.context)
        self.assertIn("allergens_data", resp.context)
        self.assertIn("allergen_hints_data", resp.context)

    def test_landbouwkeuzes_komen_uit_het_model(self) -> None:
        """De keuzelijst "Waar is het geteeld?" volgt Product.BIO_LANDBOUW_CHOICES, ook NL."""
        self.client.login(username="baker", password="pass")
        resp = self.client.get("/products/nieuw/")
        self.assertContains(resp, '<option value="nl">NL-landbouw</option>', html=True)
        self.assertContains(
            resp, '<option value="eu_niet_eu">EU-/niet-EU-landbouw</option>', html=True
        )

    def test_formulier_toont_adres_van_de_productpagina(self) -> None:
        """De basis-kaart toont de slug alleen-lezen, gevuld uit de beheer-API."""
        self.client.login(username="baker", password="pass")
        resp = self.client.get("/products/nieuw/")
        self.assertContains(resp, "Adres van de productpagina")
        self.assertContains(resp, 'x-text="product.slug"')

    def test_create_view_requires_login(self) -> None:
        """Anonymous user redirected to login."""
        resp = self.client.get("/products/nieuw/")
        self.assertEqual(resp.status_code, 302)


class ProductUpdateViewTest(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.user = User.objects.create_user(username="baker", password="pass")
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.product = Product.objects.create(name="Testbrood", tenant=self.tenant)

    def test_update_view_loads(self) -> None:
        """GET product edit page returns 200."""
        self.client.login(username="baker", password="pass")
        resp = self.client.get(f"/products/{self.product.pk}/bewerken/")
        self.assertEqual(resp.status_code, 200)

    def test_update_view_context(self) -> None:
        """Context contains product_id and is_new=False."""
        self.client.login(username="baker", password="pass")
        resp = self.client.get(f"/products/{self.product.pk}/bewerken/")
        self.assertFalse(resp.context["is_new"])
        self.assertEqual(resp.context["product_id"], self.product.pk)

    def test_update_view_requires_login(self) -> None:
        """Anonymous user redirected to login."""
        resp = self.client.get(f"/products/{self.product.pk}/bewerken/")
        self.assertEqual(resp.status_code, 302)


class ProductFormCutoffFieldTest(TestCase):
    """Besteltijd-veld + concreet effectief-preview op de product-bewerkpagina.

    Het preview-rekenwerk (max + weekdag-voorbeeld) draait client-side in Alpine;
    deze test borgt de bedrading: het veld + de preview-bindingen renderen en de
    tenant-defaults (dagen + cutoff-tijd) zitten in form_config_data.
    """

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        from datetime import time

        self.tenant.order_cutoff_days = 1
        self.tenant.cutoff_time = time(18, 0)
        self.tenant.save(update_fields=["order_cutoff_days", "cutoff_time"])
        self.user = User.objects.create_user(username="baker", password="pass")
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.product = Product.objects.create(name="Bruidstaart", tenant=self.tenant)
        self.client.login(username="baker", password="pass")

    def test_availability_card_renders_besteltijd_field_and_preview(self) -> None:
        resp = self.client.get(f"/products/{self.product.pk}/bewerken/")
        self.assertContains(resp, "product.min_order_cutoff_days")
        self.assertContains(resp, "Minimale besteltijd voor dit product")
        self.assertContains(resp, "cutoffPreviewText")

    def test_config_carries_voorraad_flag(self) -> None:
        """Het voorraad-blok in de kaart Beschikbaarheid hangt aan de bakkerij-vlag."""
        self.tenant.voorraad_actief = True
        self.tenant.save(update_fields=["voorraad_actief"])
        resp = self.client.get("/products/nieuw/")
        self.assertTrue(resp.context["form_config_data"]["tenant_voorraad_actief"])

    def test_config_carries_tenant_cutoff_defaults(self) -> None:
        resp = self.client.get(f"/products/{self.product.pk}/bewerken/")
        config = resp.context["form_config_data"]
        self.assertEqual(config["tenant_order_cutoff_days"], 1)
        self.assertEqual(config["tenant_cutoff_time"], "18:00")


class PrijscategorieenSettingsCutoffTest(TestCase):
    """De besteltijd-velden renderen op de prijscategorie-instellingenpagina.

    Regressie-guard: de velden zaten op PriceCategoryForm (COMMIT_5) maar de
    handmatig-gerenderde settings-template miste de inputs. Deze test vangt dat.
    """

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.user = User.objects.create_user(username="baker", password="pass")
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="baker", password="pass")

    def test_settings_page_renders_cutoff_inputs(self) -> None:
        resp = self.client.get("/settings/prijscategorieen/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'name="cutoff_time"')
        self.assertContains(resp, 'name="order_cutoff_days"')


class CategoryProductsApiTests(MadeFlowTestCase):
    """GET /products/api/categories/<id>/products/ - lijst voor het sleep-paneel."""

    def setUp(self) -> None:
        super().setUp()
        self.category = ProductCategory.objects.create(tenant=self.tenant, name="Brood")
        self.p_a = self._product("Appel", 1)
        self.p_b = self._product("Banaan", 0)

    def _product(
        self, name: str, order: int, *, active: bool = True, archived: bool = False
    ) -> Product:
        product = Product.objects.create(
            tenant=self.tenant,
            name=name,
            webshop_order=order,
            is_active=active,
            is_archived=archived,
            vat_category=self.vat_laag,
        )
        product.categories.add(self.category)
        return product

    def _url(self, category_id: int) -> str:
        return f"/products/api/categories/{category_id}/products/"

    def test_returns_products_in_webshop_order_fallback(self) -> None:
        """Zonder PCO-rijen vallen producten terug op webshop_order (b=0 voor a=1)."""
        resp = self.client.get(self._url(self.category.pk))
        self.assertEqual(resp.status_code, 200)
        ids = [p["id"] for p in resp.json()]
        self.assertEqual(ids, [self.p_b.pk, self.p_a.pk])

    def test_pco_order_respected_with_fallback(self) -> None:
        """Producten met een PCO-rij volgen die order; producten zonder vallen terug.

        p_a krijgt PCO-order 0 (vooraan), p_b heeft geen rij en valt terug op
        webshop_order 0. Bij gelijke effectieve volgorde beslist de naam (Appel < Banaan).
        """
        ProductCategoryOrder.objects.create(
            tenant=self.tenant, product=self.p_a, category=self.category, order=0
        )
        resp = self.client.get(self._url(self.category.pk))
        ids = [p["id"] for p in resp.json()]
        self.assertEqual(ids, [self.p_a.pk, self.p_b.pk])

    def test_archived_product_excluded(self) -> None:
        """Een gearchiveerd product verschijnt niet in de lijst."""
        archived = self._product("Gearchiveerd", 5, archived=True)
        resp = self.client.get(self._url(self.category.pk))
        ids = [p["id"] for p in resp.json()]
        self.assertNotIn(archived.pk, ids)

    def test_inactive_product_excluded(self) -> None:
        """Een inactief product verschijnt niet in de lijst."""
        inactive = self._product("Inactief", 5, active=False)
        resp = self.client.get(self._url(self.category.pk))
        ids = [p["id"] for p in resp.json()]
        self.assertNotIn(inactive.pk, ids)

    def test_other_tenant_category_404(self) -> None:
        """Een categorie van een andere tenant geeft 404."""
        other = Tenant.objects.create(name="Ander", slug="ander-get")
        other_cat = ProductCategory.objects.create(tenant=other, name="Extern")
        resp = self.client.get(self._url(other_cat.pk))
        self.assertEqual(resp.status_code, 404)

    def test_query_budget_no_n_plus_one(self) -> None:
        """De lijst draait op een vast querybudget (geen N+1 op prijs/thumbnail)."""
        for index, name in enumerate(["Croissant", "Donut", "Eclair"]):
            self._product(name, index + 10)
        # Vast budget ongeacht productaantal: prijzen + PCO-orders elk in 1 IN-query,
        # geen N+1. Was 10 voor COMMIT_3; +1 voor de PCO-order-query (per-categorie volgorde).
        # Permanente intrekking: drie vaste generatiequeries, onafhankelijk van aantallen.
        with self.assertNumQueries(14):
            self.client.get(self._url(self.category.pk))

    def test_price_follows_display_incl_vat(self) -> None:
        """De paneel-prijs volgt PriceCategory.display_incl_vat (incl voor retail)."""
        self.price_category.display_incl_vat = True
        self.price_category.save(update_fields=["display_incl_vat"])
        product = self._product("Met prijs", 9)
        ProductPrice.objects.create(
            product=product,
            category=self.price_category,
            price=Decimal("2.50"),
            is_available=True,
        )
        resp = self.client.get(self._url(self.category.pk))
        row = next(p for p in resp.json() if p["id"] == product.id)
        # 2,50 excl * 1,09 BTW = 2,725 -> ROUND_HALF_UP -> 2,73
        self.assertEqual(row["price"], "2.73")


class CategoryProductsReorderApiTests(MadeFlowTestCase):
    """POST /products/api/categories/<id>/products/reorder/."""

    def setUp(self) -> None:
        super().setUp()
        self.category = ProductCategory.objects.create(tenant=self.tenant, name="Brood")
        self.p_a = self._product("Appel", 0)
        self.p_b = self._product("Banaan", 1)

    def _product(self, name: str, order: int) -> Product:
        product = Product.objects.create(tenant=self.tenant, name=name, webshop_order=order)
        product.categories.add(self.category)
        return product

    def _post(self, category_id: int, payload: Any) -> Any:
        return self.client.post(
            f"/products/api/categories/{category_id}/products/reorder/",
            json.dumps(payload),
            content_type="application/json",
        )

    def test_reorder_happy(self) -> None:
        """Geldige volgorde -> 200, PCO-rijen geschreven, webshop_order ongewijzigd."""
        resp = self._post(self.category.pk, {"ids": [self.p_b.pk, self.p_a.pk]})
        self.assertEqual(resp.status_code, 200)
        pco = dict(
            ProductCategoryOrder.objects.filter(category=self.category).values_list(
                "product_id", "order"
            )
        )
        self.assertEqual(pco, {self.p_b.pk: 0, self.p_a.pk: 1})
        # Alles-volgorde blijft onaangeroerd.
        self.p_a.refresh_from_db()
        self.p_b.refresh_from_db()
        self.assertEqual(self.p_a.webshop_order, 0)
        self.assertEqual(self.p_b.webshop_order, 1)

    def test_empty_ids_400(self) -> None:
        """Lege ids -> 400 via serializer, geen state-change."""
        resp = self._post(self.category.pk, {"ids": []})
        self.assertEqual(resp.status_code, 400)

    def test_malformed_json_400(self) -> None:
        """Ongeldige JSON -> 400."""
        resp = self.client.post(
            f"/products/api/categories/{self.category.pk}/products/reorder/",
            "{niet json",
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_foreign_tenant_id_400(self) -> None:
        """Een product-ID van een andere tenant -> 400, geen state-change."""
        other = Tenant.objects.create(name="Ander", slug="ander-post")
        foreign = Product.objects.create(tenant=other, name="Extern", webshop_order=0)
        resp = self._post(self.category.pk, {"ids": [self.p_a.pk, foreign.pk]})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(ProductCategoryOrder.objects.count(), 0)
        self.p_a.refresh_from_db()
        self.assertEqual(self.p_a.webshop_order, 0)

    def test_id_outside_category_400(self) -> None:
        """Een product dat niet in de categorie zit -> 400."""
        other_cat = ProductCategory.objects.create(tenant=self.tenant, name="Gebak")
        outsider = Product.objects.create(tenant=self.tenant, name="Taart", webshop_order=3)
        outsider.categories.add(other_cat)
        resp = self._post(self.category.pk, {"ids": [self.p_a.pk, outsider.pk]})
        self.assertEqual(resp.status_code, 400)

    def test_anonymous_redirected_to_login(self) -> None:
        """Anonieme gebruiker wordt naar login geredirect."""
        anon = Client()
        resp = anon.post(
            f"/products/api/categories/{self.category.pk}/products/reorder/",
            json.dumps({"ids": [self.p_a.pk]}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/login/", resp.url)  # type: ignore[attr-defined]


class ProductsWebshopOrderApiTests(MadeFlowTestCase):
    """GET /products/api/products/webshop-order/ - het Alles-paneel."""

    URL = "/products/api/products/webshop-order/"

    def setUp(self) -> None:
        super().setUp()
        self.p_a = self._product("Appel", 1)
        self.p_b = self._product("Banaan", 0)

    def _product(
        self,
        name: str,
        order: int,
        *,
        active: bool = True,
        archived: bool = False,
        parent: Product | None = None,
        shipping: bool = False,
    ) -> Product:
        return Product.objects.create(
            tenant=self.tenant,
            name=name,
            webshop_order=order,
            is_active=active,
            is_archived=archived,
            parent=parent,
            is_shipping_fee=shipping,
            vat_category=self.vat_laag,
        )

    def test_returns_products_in_webshop_order(self) -> None:
        """Producten komen terug in webshop_order (b=0 voor a=1)."""
        resp = self.client.get(self.URL)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual([p["id"] for p in resp.json()], [self.p_b.pk, self.p_a.pk])

    def test_excludes_non_webshop_visible(self) -> None:
        """Gearchiveerd, inactief, variant en verzendkosten verschijnen niet."""
        archived = self._product("Oud", 5, archived=True)
        inactive = self._product("Uit", 5, active=False)
        variant = self._product("Var", 5, parent=self.p_a)
        shipping = self._product("Verzend", 5, shipping=True)
        ids = [p["id"] for p in self.client.get(self.URL).json()]
        for hidden in (archived, inactive, variant, shipping):
            self.assertNotIn(hidden.pk, ids)

    def test_category_label_is_first_category(self) -> None:
        """category_label toont de eerste categorie als hint (leeg zonder categorie)."""
        cat = ProductCategory.objects.create(tenant=self.tenant, name="Brood")
        self.p_a.categories.add(cat)
        rows = {p["id"]: p for p in self.client.get(self.URL).json()}
        self.assertEqual(rows[self.p_a.pk]["category_label"], "Brood")
        self.assertEqual(rows[self.p_b.pk]["category_label"], "")

    def test_other_tenant_products_excluded(self) -> None:
        """Producten van een andere tenant verschijnen niet."""
        other = Tenant.objects.create(name="Ander", slug="ander-glob-get")
        foreign = Product.objects.create(tenant=other, name="Extern", webshop_order=0)
        ids = [p["id"] for p in self.client.get(self.URL).json()]
        self.assertNotIn(foreign.pk, ids)

    def test_query_budget(self) -> None:
        """Vast querybudget ongeacht productaantal (geen N+1 op prijs/categorie)."""
        for index, name in enumerate(["Croissant", "Donut", "Eclair"]):
            self._product(name, index + 10)
        # Permanente intrekking: drie vaste generatiequeries, onafhankelijk van aantallen.
        with self.assertNumQueries(13):
            self.client.get(self.URL)


class ProductsWebshopOrderReorderApiTests(MadeFlowTestCase):
    """POST /products/api/products/webshop-order/reorder/."""

    URL = "/products/api/products/webshop-order/reorder/"

    def setUp(self) -> None:
        super().setUp()
        self.p_a = Product.objects.create(tenant=self.tenant, name="Appel", webshop_order=0)
        self.p_b = Product.objects.create(tenant=self.tenant, name="Banaan", webshop_order=1)

    def _post(self, payload: Any) -> Any:
        return self.client.post(self.URL, json.dumps(payload), content_type="application/json")

    def test_reorder_happy(self) -> None:
        """Geldige volgorde -> 200, webshop_order geschreven, PCO ongewijzigd."""
        cat = ProductCategory.objects.create(tenant=self.tenant, name="Brood")
        self.p_a.categories.add(cat)
        ProductCategoryOrder.objects.create(
            tenant=self.tenant, product=self.p_a, category=cat, order=9
        )
        resp = self._post({"ids": [self.p_b.pk, self.p_a.pk]})
        self.assertEqual(resp.status_code, 200)
        self.p_a.refresh_from_db()
        self.p_b.refresh_from_db()
        self.assertEqual(self.p_b.webshop_order, 0)
        self.assertEqual(self.p_a.webshop_order, 1)
        # PCO niet geraakt.
        self.assertEqual(ProductCategoryOrder.objects.get(product=self.p_a, category=cat).order, 9)

    def test_empty_ids_400(self) -> None:
        """Lege ids -> 400 via serializer."""
        self.assertEqual(self._post({"ids": []}).status_code, 400)

    def test_not_a_list_400(self) -> None:
        """ids dat geen lijst is -> 400."""
        self.assertEqual(self._post({"ids": "nope"}).status_code, 400)

    def test_foreign_tenant_id_400(self) -> None:
        """Een product-ID van een andere tenant -> 400, geen state-change."""
        other = Tenant.objects.create(name="Ander", slug="ander-glob-post")
        foreign = Product.objects.create(tenant=other, name="Extern", webshop_order=0)
        resp = self._post({"ids": [self.p_a.pk, foreign.pk]})
        self.assertEqual(resp.status_code, 400)
        self.p_a.refresh_from_db()
        self.assertEqual(self.p_a.webshop_order, 0)

    def test_archived_id_400(self) -> None:
        """Een gearchiveerd product -> 400 (niet webshop-zichtbaar)."""
        archived = Product.objects.create(
            tenant=self.tenant, name="Oud", webshop_order=9, is_archived=True
        )
        self.assertEqual(self._post({"ids": [self.p_a.pk, archived.pk]}).status_code, 400)

    def test_anonymous_redirected_to_login(self) -> None:
        """Anonieme gebruiker wordt naar login geredirect."""
        anon = Client()
        resp = anon.post(
            self.URL, json.dumps({"ids": [self.p_a.pk]}), content_type="application/json"
        )
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/login/", resp.url)  # type: ignore[attr-defined]


class ProductListTabCountsTest(MadeFlowTestCase):
    """De tab-tellers (actief/inactief/archief) in de product-list shell.

    Bewijst dat de 1-aggregate-variant (COMMIT_2) exact dezelfde getallen
    geeft als de oude 3 losse counts, inclusief dat ``parents_only`` varianten
    uitsluit.
    """

    def _make(
        self, sku: str, *, is_active: bool, is_archived: bool, parent: Product | None = None
    ) -> Product:
        return Product.objects.create(
            tenant=self.tenant,
            name=sku,
            sku=sku,
            vat_category=self.vat_laag,
            is_active=is_active,
            is_archived=is_archived,
            parent=parent,
        )

    def test_tab_counts_with_mix(self) -> None:
        active1 = self._make("A1", is_active=True, is_archived=False)
        self._make("A2", is_active=True, is_archived=False)
        self._make("I1", is_active=False, is_archived=False)
        self._make("ARCH1", is_active=True, is_archived=True)
        # Variant onder een actief product: actief én niet-archief, maar moet
        # door parents_only NIET meetellen in active_count.
        self._make("A1-V", is_active=True, is_archived=False, parent=active1)

        resp = self.client.get("/products/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context["active_count"], 2)
        self.assertEqual(resp.context["inactive_count"], 1)
        self.assertEqual(resp.context["archived_count"], 1)


class ProductListTabCountsIsolationTest(TwoTenantTestCase):
    """Tenant-isolatie: producten van een andere tenant tellen niet mee."""

    def test_other_tenant_products_excluded(self) -> None:
        Product.objects.create(
            tenant=self.tenant, name="Onze", sku="OWN", vat_category=self.vat_laag, is_active=True
        )
        # Drie producten op de ANDERE tenant; mogen nooit in onze tellers landen.
        for i in range(3):
            Product.objects.create(
                tenant=self.other_tenant,
                name=f"Vreemd {i}",
                sku=f"X{i}",
                vat_category=self.other_vat_laag,
                is_active=True,
            )

        resp = self.client.get("/products/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context["active_count"], 1)
        self.assertEqual(resp.context["inactive_count"], 0)
        self.assertEqual(resp.context["archived_count"], 0)

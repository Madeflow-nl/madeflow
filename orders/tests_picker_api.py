"""Tests voor GET /orders/api/picker-products/ (R5a)."""

from __future__ import annotations

from decimal import Decimal

from django.contrib.auth.models import User
from django.db import connection
from django.test import Client, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core.models import Tenant, TenantStaff
from customers.models import Customer
from orders.models import Order
from products.models import (
    PriceCategory,
    Product,
    ProductCategory,
    ProductPrice,
    VatCategory,
)


class PickerProductsTestBase(TestCase):
    """Setup met retail-category + één Croissant + één extra product."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.user = User.objects.create_user(username="baker", password="testpass123")
        self.client = Client()
        TenantStaff.objects.create(
            user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_EMPLOYEE
        )
        self.client.login(username="baker", password="testpass123")

        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="retail",
            defaults={"name": "Retail", "display_order": 0, "is_default": True},
        )

        self.vat_low, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            name="Laag",
            defaults={"rate": Decimal("0.09")},
        )

        self.cat_brood = ProductCategory.objects.create(
            tenant=self.tenant,
            name="Brood",
            slug="brood",
            is_active=True,
            show_in_pos=True,
            display_order=0,
        )

        self.croissant = Product.objects.create(
            tenant=self.tenant,
            name="Croissant",
            sku="CR1",
            vat_category=self.vat_low,
        )
        self.croissant.categories.add(self.cat_brood)
        ProductPrice.objects.create(
            product=self.croissant,
            category=self.retail,
            price=Decimal("2.00"),
            is_available=True,
        )

        self.volkoren = Product.objects.create(
            tenant=self.tenant,
            name="Volkoren",
            sku="VK1",
            vat_category=self.vat_low,
        )
        ProductPrice.objects.create(
            product=self.volkoren,
            category=self.retail,
            price=Decimal("3.50"),
            is_available=True,
        )

    def _url(self) -> str:
        return reverse("orders:picker_products")


class PickerProductsShapeTests(PickerProductsTestBase):
    """Verifieer de rijke response-shape en paginering."""

    def test_returns_rich_shape(self) -> None:
        resp = self.client.get(self._url())
        self.assertEqual(resp.status_code, 200)
        data = resp.json()

        self.assertIn("products", data)
        self.assertIn("page", data)
        self.assertIn("page_size", data)
        self.assertIn("total", data)
        self.assertIn("total_pages", data)
        self.assertIn("has_more", data)

        croissant_dict = next(p for p in data["products"] if p["sku"] == "CR1")
        for key in (
            "id",
            "name",
            "sku",
            "image_url",
            "categories",
            "prices",
            "variants",
            "options",
            "available_from",
            "available_until",
            "available_days",
        ):
            self.assertIn(key, croissant_dict, f"Missing key {key}")
        self.assertIn("retail", croissant_dict["prices"])
        self.assertIn("excl", croissant_dict["prices"]["retail"])
        self.assertIn("incl", croissant_dict["prices"]["retail"])
        self.assertEqual(croissant_dict["categories"], ["brood"])

    def test_paginates(self) -> None:
        for index in range(28):
            extra = Product.objects.create(
                tenant=self.tenant,
                name=f"Brood-{index:02d}",
                sku=f"BR{index:02d}",
                vat_category=self.vat_low,
            )
            ProductPrice.objects.create(
                product=extra, category=self.retail, price=Decimal("1.00"), is_available=True
            )

        resp = self.client.get(self._url() + "?page=1&page_size=10")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(len(data["products"]), 10)
        self.assertEqual(data["total"], 30)
        self.assertEqual(data["total_pages"], 3)
        self.assertTrue(data["has_more"])
        self.assertEqual(data["page"], 1)

    def test_paginates_last_page_has_more_false(self) -> None:
        for index in range(28):
            extra = Product.objects.create(
                tenant=self.tenant,
                name=f"Brood-{index:02d}",
                sku=f"BR{index:02d}",
                vat_category=self.vat_low,
            )
            ProductPrice.objects.create(
                product=extra, category=self.retail, price=Decimal("1.00"), is_available=True
            )

        resp = self.client.get(self._url() + "?page=3&page_size=10")
        data = resp.json()
        self.assertEqual(len(data["products"]), 10)
        self.assertFalse(data["has_more"])

    def test_default_page_size_50(self) -> None:
        resp = self.client.get(self._url())
        data = resp.json()
        self.assertEqual(data["page_size"], 50)


class PickerProductsSearchTests(PickerProductsTestBase):
    def test_search_by_name(self) -> None:
        resp = self.client.get(self._url() + "?search=crois")
        data = resp.json()
        skus = [p["sku"] for p in data["products"]]
        self.assertIn("CR1", skus)
        self.assertNotIn("VK1", skus)

    def test_search_by_sku(self) -> None:
        resp = self.client.get(self._url() + "?search=VK1")
        data = resp.json()
        skus = [p["sku"] for p in data["products"]]
        self.assertEqual(skus, ["VK1"])


class PickerZonderPrijsTests(PickerProductsTestBase):
    """Klikproef 11 dec 2026, punt 5: zoeken op 'KG Busbrood' bij Nieuwe bestelling toonde
    alleen A; B en C (zonder prijs) ontbraken zonder melding. Ze staan nu als namen in
    ``zonder_prijs``, de picker zegt dat ze een prijs nodig hebben."""

    def setUp(self) -> None:
        super().setUp()
        self.a = Product.objects.create(
            tenant=self.tenant, name="KG Busbrood A", vat_category=self.vat_low
        )
        ProductPrice.objects.create(
            product=self.a, category=self.retail, price=Decimal("5.00"), is_available=True
        )
        for naam in ("KG Busbrood B", "KG Busbrood C leeg"):
            Product.objects.create(tenant=self.tenant, name=naam, vat_category=self.vat_low)
        self.uit = Product.objects.create(
            tenant=self.tenant, name="KG Busbrood uit", vat_category=self.vat_low
        )
        ProductPrice.objects.create(
            product=self.uit, category=self.retail, price=Decimal("5.00"), is_available=False
        )

    def test_zoeken_noemt_producten_zonder_prijs(self) -> None:
        data = self.client.get(self._url() + "?search=KG+Busbrood").json()
        self.assertEqual([p["name"] for p in data["products"]], ["KG Busbrood A"])
        self.assertEqual(data["zonder_prijs"], ["KG Busbrood B", "KG Busbrood C leeg"])

    def test_zonder_zoekterm_geen_lijst(self) -> None:
        self.assertEqual(self.client.get(self._url()).json()["zonder_prijs"], [])

    def test_nieuwe_bestelling_heeft_de_melding_in_de_kiezer(self) -> None:
        resp = self.client.get(reverse("orders:create"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "data-zonder-prijs")
        self.assertContains(resp, "Zonder prijs, dus niet te bestellen: %(namen)s.")

    def test_hooguit_vijf_namen(self) -> None:
        for i in range(6):
            Product.objects.create(
                tenant=self.tenant, name=f"KG Busbrood {i}", vat_category=self.vat_low
            )
        data = self.client.get(self._url() + "?search=KG+Busbrood").json()
        self.assertEqual(len(data["zonder_prijs"]), 5)


class PickerProductsFilterTests(PickerProductsTestBase):
    def test_excludes_archived(self) -> None:
        self.croissant.is_archived = True
        self.croissant.save(update_fields=["is_archived"])
        resp = self.client.get(self._url())
        data = resp.json()
        skus = [p["sku"] for p in data["products"]]
        self.assertNotIn("CR1", skus)
        self.assertIn("VK1", skus)

    def test_excludes_inactive(self) -> None:
        self.croissant.is_active = False
        self.croissant.save(update_fields=["is_active"])
        resp = self.client.get(self._url())
        data = resp.json()
        skus = [p["sku"] for p in data["products"]]
        self.assertNotIn("CR1", skus)


class PickerProductsAuthTests(PickerProductsTestBase):
    def test_requires_login(self) -> None:
        anon = Client()
        resp = anon.get(self._url())
        self.assertIn(resp.status_code, (302, 401, 403))

    def test_cashier_level_allowed(self) -> None:
        # De kassa-POS (cashier-niveau) hergebruikt dit endpoint, dus een
        # cashier mag de productlijst lezen.
        staff = TenantStaff.objects.get(user=self.user, tenant=self.tenant)
        staff.role = TenantStaff.ROLE_CASHIER
        staff.save(update_fields=["role"])
        self.client.force_login(self.user)
        resp = self.client.get(self._url())
        self.assertEqual(resp.status_code, 200)

    def test_user_without_staff_denied(self) -> None:
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).delete()
        # Toets de viewpermission met een geldige sessie zonder personeelsrechten.
        self.client.force_login(self.user)
        resp = self.client.get(self._url())
        self.assertEqual(resp.status_code, 403)


class PickerProductsValidationTests(PickerProductsTestBase):
    def test_invalid_page_negative(self) -> None:
        resp = self.client.get(self._url() + "?page=-1")
        self.assertEqual(resp.status_code, 400)

    def test_invalid_page_size_too_large(self) -> None:
        resp = self.client.get(self._url() + "?page_size=501")
        self.assertEqual(resp.status_code, 400)

    def test_valid_price_category_slug(self) -> None:
        resp = self.client.get(self._url() + "?price_category=retail")
        self.assertEqual(resp.status_code, 200)

    def test_missing_price_category_defaults_to_blank(self) -> None:
        resp = self.client.get(self._url())
        self.assertEqual(resp.status_code, 200)

    def test_price_category_too_long(self) -> None:
        resp = self.client.get(self._url() + "?price_category=" + ("x" * 51))
        self.assertEqual(resp.status_code, 400)


class PickerCategoriesTests(PickerProductsTestBase):
    """Tests voor GET /orders/api/picker-categories/."""

    def _categories_url(self) -> str:
        return reverse("orders:picker_categories")

    def test_returns_active_categories(self) -> None:
        ProductCategory.objects.create(
            tenant=self.tenant,
            name="Zoetwaren",
            slug="zoetwaren",
            is_active=True,
            show_in_pos=False,
            display_order=1,
        )
        resp = self.client.get(self._categories_url())
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        slugs = [c["slug"] for c in data]
        self.assertIn("brood", slugs)
        self.assertIn("zoetwaren", slugs)

    def test_excludes_inactive(self) -> None:
        ProductCategory.objects.create(
            tenant=self.tenant,
            name="Gearchiveerd",
            slug="gearchiveerd",
            is_active=False,
            show_in_pos=True,
            display_order=2,
        )
        resp = self.client.get(self._categories_url())
        data = resp.json()
        slugs = [c["slug"] for c in data]
        self.assertNotIn("gearchiveerd", slugs)

    def test_ignores_show_in_pos_flag(self) -> None:
        """Picker-categories levert ook categorieën met show_in_pos=False."""
        ProductCategory.objects.create(
            tenant=self.tenant,
            name="Webshop only",
            slug="webshop-only",
            is_active=True,
            show_in_pos=False,
            display_order=3,
        )
        resp = self.client.get(self._categories_url())
        data = resp.json()
        slugs = [c["slug"] for c in data]
        self.assertIn("webshop-only", slugs)


class PickerProductsOrderContextTests(PickerProductsTestBase):
    """Bij order_id wordt klant's prijscategorie als availability-filter gebruikt."""

    def test_order_id_uses_customer_price_category(self) -> None:
        b2b = PriceCategory.objects.create(
            tenant=self.tenant, slug="b2b", name="B2B", display_order=1
        )
        customer = Customer.objects.create(
            tenant=self.tenant, name="Slager Jansen", price_category=b2b
        )
        order = Order.objects.create(
            tenant=self.tenant,
            customer=customer,
            order_date="2026-05-22",
            total=Decimal("0"),
            status="pending",
        )
        ProductPrice.objects.create(
            product=self.croissant, category=b2b, price=Decimal("1.80"), is_available=True
        )
        ProductPrice.objects.update_or_create(
            product=self.volkoren,
            category=b2b,
            defaults={"price": Decimal("3.00"), "is_available": False},
        )

        resp = self.client.get(self._url() + f"?order_id={order.pk}")
        data = resp.json()
        skus = [p["sku"] for p in data["products"]]
        self.assertIn("CR1", skus)
        self.assertNotIn("VK1", skus)


class PickerProductsPriceCategoryTests(PickerProductsTestBase):
    """De `price_category`-slug filtert los van `order_id` (regressie R5)."""

    def setUp(self) -> None:
        super().setUp()
        # Groothandel-categorie + een product dat ALLEEN daar beschikbaar is.
        self.groothandel = PriceCategory.objects.create(
            tenant=self.tenant, slug="groothandel", name="Groothandel", display_order=1
        )
        self.bulkbrood = Product.objects.create(
            tenant=self.tenant,
            name="Bulkbrood",
            sku="BULK1",
            vat_category=self.vat_low,
        )
        ProductPrice.objects.create(
            product=self.bulkbrood,
            category=self.groothandel,
            price=Decimal("1.20"),
            is_available=True,
        )
        # Bewust GEEN retail-prijs voor bulkbrood: zo valt het in de
        # retail-default-lijst weg en alleen in de groothandel-lijst op.

    def test_price_category_shows_category_only_product(self) -> None:
        """Met groothandel-slug (zonder order_id) verschijnt het bulkbrood."""
        resp = self.client.get(self._url() + "?price_category=groothandel")
        self.assertEqual(resp.status_code, 200)
        skus = [p["sku"] for p in resp.json()["products"]]
        self.assertIn("BULK1", skus)

    def test_without_param_falls_back_to_retail_default(self) -> None:
        """Zonder param valt het terug op retail-default: bulkbrood weg."""
        resp = self.client.get(self._url())
        self.assertEqual(resp.status_code, 200)
        skus = [p["sku"] for p in resp.json()["products"]]
        self.assertNotIn("BULK1", skus)
        self.assertIn("CR1", skus)

    def test_price_category_wins_over_order_id(self) -> None:
        """Slug + order_id samen: de slug bepaalt de categorie."""
        b2b = PriceCategory.objects.create(
            tenant=self.tenant, slug="b2b", name="B2B", display_order=2
        )
        customer = Customer.objects.create(
            tenant=self.tenant, name="Slager Jansen", price_category=b2b
        )
        order = Order.objects.create(
            tenant=self.tenant,
            customer=customer,
            order_date="2026-05-22",
            total=Decimal("0"),
            status="pending",
        )
        # bulkbrood is NIET beschikbaar in b2b, wel in groothandel.
        resp = self.client.get(self._url() + f"?price_category=groothandel&order_id={order.pk}")
        self.assertEqual(resp.status_code, 200)
        skus = [p["sku"] for p in resp.json()["products"]]
        self.assertIn("BULK1", skus)

    def test_unknown_slug_falls_back_to_default(self) -> None:
        """Onbestaande slug: fail-safe terugval op default, geen crash."""
        resp = self.client.get(self._url() + "?price_category=bestaat-niet")
        self.assertEqual(resp.status_code, 200)
        skus = [p["sku"] for p in resp.json()["products"]]
        self.assertNotIn("BULK1", skus)
        self.assertIn("CR1", skus)

    def test_cross_tenant_slug_does_not_resolve(self) -> None:
        """Slug van tenant B resolt niet voor tenant A: geen cross-tenant lek."""
        other_tenant = Tenant.objects.create(name="Andere Bakker", slug="andere-pk")
        PriceCategory.objects.create(
            tenant=other_tenant, slug="vreemd", name="Vreemd", display_order=0
        )
        other_product = Product.objects.create(
            tenant=other_tenant,
            name="Geheim brood",
            sku="GEHEIM1",
            vat_category=self.vat_low,
        )
        ProductPrice.objects.create(
            product=other_product,
            category=PriceCategory.objects.get(tenant=other_tenant, slug="vreemd"),
            price=Decimal("9.99"),
            is_available=True,
        )

        resp = self.client.get(self._url() + "?price_category=vreemd")
        self.assertEqual(resp.status_code, 200)
        skus = [p["sku"] for p in resp.json()["products"]]
        # Geen product uit de andere tenant, en terugval op retail-default.
        self.assertNotIn("GEHEIM1", skus)
        self.assertNotIn("BULK1", skus)
        self.assertIn("CR1", skus)

    def test_query_budget_with_price_category(self) -> None:
        """De slug-resolutie verhoogt het query-budget niet t.o.v. de baseline.

        Vergelijk apples-to-apples: `?price_category=retail` resolt naar
        dezelfde categorie als de no-param default, dus dezelfde productenset.
        Als de slug-lookup een extra query zou kosten, valt dat hier op.
        """
        # Warm up sessie/auth/maintenance caches buiten de meting.
        self.client.get(self._url())

        with CaptureQueriesContext(connection) as default_ctx:
            self.client.get(self._url())
        with CaptureQueriesContext(connection) as slug_ctx:
            self.client.get(self._url() + "?price_category=retail")

        self.assertEqual(len(slug_ctx), len(default_ctx))


class FreeLineConfigTests(PickerProductsTestBase):
    """GET /orders/api/free-line-config/: presets + BTW-categorieen, tenant-gescoped."""

    def _config_url(self) -> str:
        return reverse("orders:free_line_config")

    def test_returns_presets_and_vat_categories(self) -> None:
        from orders.models import FreeLinePreset

        FreeLinePreset.objects.create(
            tenant=self.tenant, name="Statiegeld", vat_category=self.vat_low, ledger_category="8001"
        )
        resp = self.client.get(self._config_url())
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIn("Statiegeld", [p["name"] for p in data["presets"]])
        self.assertTrue(data["vat_categories"])

    def test_only_active_presets(self) -> None:
        from orders.models import FreeLinePreset

        FreeLinePreset.objects.create(
            tenant=self.tenant, name="Actief", vat_category=self.vat_low, ledger_category="8001"
        )
        FreeLinePreset.objects.create(
            tenant=self.tenant,
            name="Inactief",
            vat_category=self.vat_low,
            ledger_category="8002",
            is_active=False,
        )
        names = [p["name"] for p in self.client.get(self._config_url()).json()["presets"]]
        self.assertIn("Actief", names)
        self.assertNotIn("Inactief", names)

    def test_requires_auth(self) -> None:
        self.client.logout()
        resp = self.client.get(self._config_url())
        self.assertIn(resp.status_code, (302, 403))


class PickerProductsQueryBudgetSchaalTests(PickerProductsTestBase):
    """Het aantal queries groeit niet mee met het aantal producten (20 nov 2026).

    Eerder deed `resolve_price` per product per prijscategorie een query; bij een grote bakkerij
    laadde de kassalijst daardoor 11 tot 14 seconden.
    """

    def _maak(self, aantal: int, start: int) -> None:
        for i in range(start, start + aantal):
            hoofd = Product.objects.create(
                tenant=self.tenant, name=f"Schaal {i}", sku=f"SCH{i}", vat_category=self.vat_low
            )
            ProductPrice.objects.create(
                product=hoofd, category=self.retail, price=Decimal("2"), is_available=True
            )
            variant = Product.objects.create(
                tenant=self.tenant,
                name=f"Schaal {i} klein",
                sku=f"SCH{i}K",
                parent=hoofd,
                variant_name="klein",
                vat_category=self.vat_low,
            )
            ProductPrice.objects.create(
                product=variant, category=self.retail, price=Decimal("1"), is_available=True
            )

    def test_queries_vlak_bij_meer_producten(self) -> None:
        url = self._url() + "?page_size=500&price_category=retail"
        self._maak(3, 0)
        self.client.get(url)
        with CaptureQueriesContext(connection) as weinig:
            self.client.get(url)
        self._maak(20, 100)
        with CaptureQueriesContext(connection) as veel:
            resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(veel), len(weinig))

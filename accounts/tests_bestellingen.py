"""Tests for bestelgeschiedenis, bestel opnieuw, herinnerings-banner, nieuw voor u (G8)."""

from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.models import CustomerAccount
from core.models import Tenant
from core.test_base import FrozenTimeMixin
from customers.models import Customer
from orders.models import Order, OrderLine, PickupLocation
from products.models import (
    PriceCategory,
    Product,
    ProductCategory,
    ProductPrice,
    VatCategory,
)


def _create_order(customer: Customer, tenant: Tenant | None = None, **kwargs: Any) -> Order:
    """Helper om snel een order aan te maken."""
    defaults: dict[str, Any] = {
        "tenant": tenant or Tenant.load(),
        "customer": customer,
        "status": "completed",
        "payment_method": "mollie",
        "total": Decimal("10.00"),
        "total_tax": Decimal("0.83"),
        "fulfilment_type": "pickup",
        "order_date": timezone.now(),
    }
    defaults.update(kwargs)
    return Order.objects.create(**defaults)


@override_settings(ROOT_URLCONF="shop.urls")
class BestellingenPageTest(TestCase):
    """Tests voor de bestelgeschiedenis pagina."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail"}
        )
        self.vat_laag, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant, slug="laag", defaults={"name": "Laag", "rate": Decimal("0.0900")}
        )

        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Test Klant", email="klant@test.nl", phone="0612345678"
        )
        self.user = User.objects.create_user(
            username="klant@test.nl", email="klant@test.nl", password="testpass123"
        )
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
        )

        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Croissant",
            sku="CR-001",
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.retail, price=Decimal("2.50")
        )

        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )

    def test_redirect_when_not_logged_in(self) -> None:
        """Niet ingelogd: redirect naar login."""
        response = self.client.get("/account/bestellingen/")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/account/login/", response.url)  # type: ignore[attr-defined]

    def test_logged_in_sees_own_orders(self) -> None:
        """Ingelogde klant ziet eigen orders."""
        order = _create_order(self.customer)
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("2.50"),
            total_price=Decimal("5.00"),
        )
        self.client.login(username="klant@test.nl", password="testpass123")
        response = self.client.get("/account/bestellingen/")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["has_orders"])
        overview = response.context["overview"]
        # Default _create_order maakt status=completed zonder pickup_date → past.
        self.assertEqual(len(overview.past) + len(overview.active), 1)

    def test_reorder_items_json_contains_product_data(self) -> None:
        """Bestel opnieuw cart_items bevat product_id, name, price, quantity."""
        order = _create_order(self.customer)
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=3,
            unit_price=Decimal("2.50"),
            total_price=Decimal("7.50"),
            total_tax=Decimal("0.62"),
        )
        self.client.login(username="klant@test.nl", password="testpass123")
        response = self.client.get("/account/bestellingen/")
        overview = response.context["overview"]
        items = (overview.past + overview.active)[0].cart_items
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["product_id"], self.product.pk)
        self.assertEqual(items[0]["name"], "Croissant")
        self.assertEqual(items[0]["quantity"], 3)

    def test_reorder_price_reflects_account_discount(self) -> None:
        """COMMIT_4: self-service 'huidige prijs' (reorder-cart) is gekort voor de klant."""
        self.account.discount_percentage = Decimal("10")
        self.account.save(update_fields=["discount_percentage"])
        order = _create_order(self.customer)
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("2.50"),
            total_price=Decimal("2.50"),
            total_tax=Decimal("0.21"),
        )
        self.client.login(username="klant@test.nl", password="testpass123")
        response = self.client.get("/account/bestellingen/")
        overview = response.context["overview"]
        items = (overview.past + overview.active)[0].cart_items
        # huidige prijs 2.50 -10% = 2.25 excl -> incl 2.25*1.09 = 2.45
        self.assertEqual(items[0]["price"], "2.45")

    def test_shipping_fee_excluded_from_reorder(self) -> None:
        """Verzendkosten-product wordt uitgesloten van bestel opnieuw."""
        shipping = Product.objects.create(
            tenant=self.tenant,
            name="Verzendkosten",
            sku="SHIP-001",
            is_active=True,
            is_shipping_fee=True,
            vat_category=self.vat_laag,
        )
        order = _create_order(self.customer)
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("2.50"),
            total_price=Decimal("2.50"),
        )
        OrderLine.objects.create(
            order=order,
            product=shipping,
            quantity=1,
            unit_price=Decimal("5.00"),
            total_price=Decimal("5.00"),
        )
        self.client.login(username="klant@test.nl", password="testpass123")
        response = self.client.get("/account/bestellingen/")
        overview = response.context["overview"]
        items = (overview.past + overview.active)[0].cart_items
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["name"], "Croissant")

    def test_page_renders_with_welkom_param(self) -> None:
        """Pagina rendert zonder crash met ?welkom=1 query param."""
        self.client.login(username="klant@test.nl", password="testpass123")
        response = self.client.get("/account/bestellingen/?welkom=1&dag=3&dagnaam=woensdag")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "welcomeModal")

    def test_page_renders_without_welkom_param(self) -> None:
        """Pagina rendert normaal zonder welkom param."""
        self.client.login(username="klant@test.nl", password="testpass123")
        response = self.client.get("/account/bestellingen/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "welcomeModal")

    def test_empty_state_when_no_orders(self) -> None:
        """Lege staat als klant geen orders heeft."""
        self.client.login(username="klant@test.nl", password="testpass123")
        response = self.client.get("/account/bestellingen/")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["has_orders"])
        self.assertIsNotNone(response.context["fun_fact"])

    def test_fun_fact_only_on_empty_state(self) -> None:
        """Fun fact alleen bij lege staat, niet als er orders zijn."""
        _create_order(self.customer)
        self.client.login(username="klant@test.nl", password="testpass123")
        response = self.client.get("/account/bestellingen/")
        self.assertIsNone(response.context["fun_fact"])


@override_settings(ROOT_URLCONF="shop.urls")
class BestellingenTenantIsolationTest(TestCase):
    """Orders van een andere tenant zijn niet zichtbaar."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail"}
        )

        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Klant A", email="a@test.nl", phone="0611111111"
        )
        self.user = User.objects.create_user(
            username="a@test.nl", email="a@test.nl", password="testpass123"
        )
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
        )

        # Order van een andere klant
        self.other_customer = Customer.objects.create(
            tenant=self.tenant, name="Klant B", email="b@test.nl", phone="0622222222"
        )
        _create_order(self.other_customer, tenant=self.tenant)

    def test_other_customer_orders_not_visible(self) -> None:
        """Orders van andere klant zijn niet zichtbaar."""
        self.client.login(username="a@test.nl", password="testpass123")
        response = self.client.get("/account/bestellingen/")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["has_orders"])


@override_settings(ROOT_URLCONF="shop.urls")
class ReminderBannerTest(FrozenTimeMixin, TestCase):
    """Tests voor de herinnerings-banner."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant = Tenant.load()
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail"}
        )

        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Vaste Klant", email="vast@test.nl", phone="0633333333"
        )
        self.user = User.objects.create_user(
            username="vast@test.nl", email="vast@test.nl", password="testpass123"
        )
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
        )

    def test_banner_shown_when_pattern_detected(self) -> None:
        """Banner verschijnt bij herhalend bestelpatroon."""
        # 2 orders op dezelfde bevroren weekdag → patroon (FrozenTimeMixin bevriest auto_now_add)
        _create_order(self.customer)
        _create_order(self.customer)

        self.client.login(username="vast@test.nl", password="testpass123")
        response = self.client.get("/account/bestellingen/")
        self.assertTrue(response.context["show_reminder_banner"])
        self.assertIsNotNone(response.context["reminder_weekday"])

    def test_banner_hidden_when_already_shown(self) -> None:
        """Banner verborgen als reminder_shown al True is."""
        self.account.reminder_shown = True
        self.account.save(update_fields=["reminder_shown"])

        _create_order(self.customer)
        _create_order(self.customer)

        self.client.login(username="vast@test.nl", password="testpass123")
        response = self.client.get("/account/bestellingen/")
        self.assertFalse(response.context["show_reminder_banner"])

    def test_banner_hidden_when_reminder_already_set(self) -> None:
        """Banner verborgen als klant al een herinnering heeft."""
        self.account.reminder_days = [0]  # maandag
        self.account.save(update_fields=["reminder_days"])

        self.client.login(username="vast@test.nl", password="testpass123")
        response = self.client.get("/account/bestellingen/")
        self.assertFalse(response.context["show_reminder_banner"])

    def test_accept_reminder_sets_day(self) -> None:
        """Herinnering accepteren zet reminder_days en reminder_shown."""
        self.client.login(username="vast@test.nl", password="testpass123")
        response = self.client.post(
            "/account/herinnering/instellen/",
            data=json.dumps({"weekday": 2}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.account.refresh_from_db()
        self.assertEqual(self.account.reminder_days, [2])
        self.assertTrue(self.account.reminder_shown)

    def test_dismiss_reminder_sets_shown(self) -> None:
        """Herinnering weigeren zet reminder_shown op True."""
        self.client.login(username="vast@test.nl", password="testpass123")
        response = self.client.post(
            "/account/herinnering/weigeren/",
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.account.refresh_from_db()
        self.assertTrue(self.account.reminder_shown)
        self.assertEqual(self.account.reminder_days, [])

    def test_disable_reminder_clears_day(self) -> None:
        """Herinnering uitschrijven zet reminder_days op []."""
        self.account.reminder_days = [3]
        self.account.save(update_fields=["reminder_days"])

        self.client.login(username="vast@test.nl", password="testpass123")
        response = self.client.post(
            "/account/herinnering/uitschrijven-interface/",
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.account.refresh_from_db()
        self.assertEqual(self.account.reminder_days, [])

    def test_active_reminder_info_in_context(self) -> None:
        """Actieve herinnering toont dagnaam in context."""
        self.account.reminder_days = [4]  # vrijdag
        self.account.save(update_fields=["reminder_days"])

        self.client.login(username="vast@test.nl", password="testpass123")
        response = self.client.get("/account/bestellingen/")
        self.assertTrue(response.context["has_active_reminder"])
        self.assertEqual(response.context["active_reminder_day_name"], "vrijdag")


@override_settings(ROOT_URLCONF="shop.urls")
class NieuwVoorUTest(TestCase):
    """Tests voor de 'Nieuw voor u' sectie."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail"}
        )
        self.vat_laag, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant, slug="laag", defaults={"name": "Laag", "rate": Decimal("0.0900")}
        )

        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Nieuw Klant", email="nieuw@test.nl", phone="0644444444"
        )
        self.user = User.objects.create_user(
            username="nieuw@test.nl", email="nieuw@test.nl", password="testpass123"
        )
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
        )

    def test_new_products_shown_when_not_ordered(self) -> None:
        """Producten met is_new_until in de toekomst die klant niet besteld heeft."""
        product = Product.objects.create(
            tenant=self.tenant,
            name="Nieuw Brood",
            sku="NB-001",
            is_active=True,
            vat_category=self.vat_laag,
            is_new_until=timezone.localdate() + timedelta(days=7),
        )
        ProductPrice.objects.create(product=product, category=self.retail, price=Decimal("4.00"))

        self.client.login(username="nieuw@test.nl", password="testpass123")
        response = self.client.get("/account/bestellingen/")
        new_products = response.context["new_products"]
        self.assertEqual(len(new_products), 1)
        self.assertEqual(new_products[0].name, "Nieuw Brood")

    def test_already_ordered_products_hidden(self) -> None:
        """Producten die klant al besteld heeft worden verborgen."""
        product = Product.objects.create(
            tenant=self.tenant,
            name="Oud Brood",
            sku="OB-001",
            is_active=True,
            vat_category=self.vat_laag,
            is_new_until=timezone.localdate() + timedelta(days=7),
        )
        ProductPrice.objects.create(product=product, category=self.retail, price=Decimal("3.50"))
        order = _create_order(self.customer)
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=1,
            unit_price=Decimal("3.50"),
            total_price=Decimal("3.50"),
        )

        self.client.login(username="nieuw@test.nl", password="testpass123")
        response = self.client.get("/account/bestellingen/")
        new_products = response.context["new_products"]
        self.assertEqual(len(new_products), 0)

    def test_expired_new_products_hidden(self) -> None:
        """Producten met verlopen is_new_until worden niet getoond."""
        Product.objects.create(
            tenant=self.tenant,
            name="Verlopen Brood",
            sku="VB-001",
            is_active=True,
            vat_category=self.vat_laag,
            is_new_until=timezone.localdate() - timedelta(days=1),
        )

        self.client.login(username="nieuw@test.nl", password="testpass123")
        response = self.client.get("/account/bestellingen/")
        new_products = response.context["new_products"]
        self.assertEqual(len(new_products), 0)


@override_settings(ROOT_URLCONF="shop.urls")
class AccountInfoTest(TestCase):
    """Tests voor accountgegevens in de bestellingen-pagina."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail"}
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Info Klant", email="info@test.nl", phone="0655555555"
        )
        self.user = User.objects.create_user(
            username="info@test.nl", email="info@test.nl", password="testpass123"
        )
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
            allows_on_account=True,
            payment_term_days=14,
        )

    def test_account_info_not_in_bestellingen_context(self) -> None:
        """COMMIT_4: blok staat nu op /account/gegevens/, niet meer hier."""
        self.client.login(username="info@test.nl", password="testpass123")
        response = self.client.get("/account/bestellingen/")
        keys = (
            "account_name",
            "account_email",
            "account_price_category",
            "account_payment_term_days",
            "account_allows_on_account",
        )
        for key in keys:
            self.assertNotIn(key, response.context)
        self.assertNotContains(response, ">Accountgegevens<")
        self.assertNotContains(response, "account-info-section")


@override_settings(ROOT_URLCONF="shop.urls")
class UpsellTest(FrozenTimeMixin, TestCase):
    """Tests voor upsell-sectie in klantportaal."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail"}
        )
        self.vat_laag, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant, slug="laag", defaults={"name": "Laag", "rate": Decimal("0.0900")}
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Upsell Klant", email="upsell@test.nl", phone="0666666666"
        )
        self.user = User.objects.create_user(
            username="upsell@test.nl", email="upsell@test.nl", password="testpass123"
        )
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
        )

    def test_upsell_empty_when_no_category(self) -> None:
        """Upsell is leeg als b2b_upsell_category niet gevuld is."""
        self.client.login(username="upsell@test.nl", password="testpass123")
        response = self.client.get("/account/bestellingen/")
        self.assertEqual(response.context["upsell_products"], [])
        self.assertEqual(response.context["upsell_category_name"], "")

    def test_upsell_shows_products_from_category(self) -> None:
        """Upsell toont producten uit de juiste categorie."""
        cat = ProductCategory.objects.create(tenant=self.tenant, name="Gebak", slug="gebak")
        product = Product.objects.create(
            tenant=self.tenant,
            name="Appeltaart",
            sku="AT-001",
            is_active=True,
            vat_category=self.vat_laag,
        )
        product.categories.add(cat)
        ProductPrice.objects.create(product=product, category=self.retail, price=Decimal("12.50"))

        self.tenant.b2b_upsell_category = cat
        self.tenant.save()

        self.client.login(username="upsell@test.nl", password="testpass123")
        response = self.client.get("/account/bestellingen/")
        self.assertEqual(len(response.context["upsell_products"]), 1)
        self.assertEqual(response.context["upsell_products"][0].name, "Appeltaart")
        self.assertEqual(response.context["upsell_category_name"], "Gebak")

    def test_upsell_excludes_already_ordered(self) -> None:
        """Upsell toont geen producten die klant al besteld heeft."""
        cat = ProductCategory.objects.create(tenant=self.tenant, name="Brood", slug="brood-upsell")
        product = Product.objects.create(
            tenant=self.tenant,
            name="Volkoren",
            sku="VK-001",
            is_active=True,
            vat_category=self.vat_laag,
        )
        product.categories.add(cat)
        ProductPrice.objects.create(product=product, category=self.retail, price=Decimal("4.00"))

        self.tenant.b2b_upsell_category = cat
        self.tenant.save()

        order = _create_order(self.customer)
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=1,
            unit_price=Decimal("4.00"),
            total_price=Decimal("4.00"),
        )

        self.client.login(username="upsell@test.nl", password="testpass123")
        response = self.client.get("/account/bestellingen/")
        self.assertEqual(len(response.context["upsell_products"]), 0)

    def _wholesale_klant_met_upsell(self) -> tuple[PriceCategory, Product, Product]:
        """Wholesale-klant; upsell-categorie met een product met en zonder groepsprijs."""
        wholesale = PriceCategory.objects.create(
            tenant=self.tenant, slug="wholesale", name="Wholesale", display_incl_vat=True
        )
        self.customer.price_category = wholesale
        self.customer.save(update_fields=["price_category"])
        cat = ProductCategory.objects.create(tenant=self.tenant, name="Zoet", slug="zoet")
        alleen_retail = Product.objects.create(
            tenant=self.tenant,
            name="Kruidnoten",
            sku="KN-001",
            is_active=True,
            vat_category=self.vat_laag,
            is_new_until=timezone.localdate() + timedelta(days=7),
        )
        met_groep = Product.objects.create(
            tenant=self.tenant,
            name="Speculaas",
            sku="SP-001",
            is_active=True,
            vat_category=self.vat_laag,
            is_new_until=timezone.localdate() + timedelta(days=7),
        )
        for p in (alleen_retail, met_groep):
            p.categories.add(cat)
            ProductPrice.objects.create(product=p, category=self.retail, price=Decimal("5.50"))
        ProductPrice.objects.create(product=met_groep, category=wholesale, price=Decimal("5.00"))
        self.tenant.b2b_upsell_category = cat
        self.tenant.save()
        return wholesale, alleen_retail, met_groep

    def test_upsell_en_nieuw_alleen_met_prijs_in_groep_van_klant(self) -> None:
        """Zonder prijs in de groep van de klant niet tonen (1 dec 2026, kruidnoten)."""
        self._wholesale_klant_met_upsell()
        self.client.login(username="upsell@test.nl", password="testpass123")
        response = self.client.get("/account/bestellingen/")
        for key in ("upsell_products", "new_products"):
            namen = [p.name for p in response.context[key]]
            self.assertEqual(namen, ["Speculaas"], key)

    def test_upsell_toont_prijs_uit_groep_van_klant(self) -> None:
        """De getoonde prijs is de groepsprijs incl. btw, niet de retailprijs."""
        self._wholesale_klant_met_upsell()
        self.client.login(username="upsell@test.nl", password="testpass123")
        response = self.client.get("/account/bestellingen/")
        product = response.context["upsell_products"][0]
        self.assertEqual(product.klantprijs, Decimal("5.45"))
        # Het mandje leest de prijs met parseFloat: punt, geen komma ("5,45" werd 5).
        self.assertContains(response, "'Speculaas', '5.45',")
        self.assertNotContains(response, "'Speculaas', '5,45',")


@override_settings(ROOT_URLCONF="shop.urls")
class ReminderUpdateTest(TestCase):
    """Tests voor het shop_reminder_update endpoint."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail"}
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Reminder Klant", email="remind@test.nl", phone="0677777777"
        )
        self.user = User.objects.create_user(
            username="remind@test.nl", email="remind@test.nl", password="testpass123"
        )
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
        )

    def test_update_multiple_days(self) -> None:
        """Meerdere weekdagen instellen werkt."""
        self.client.login(username="remind@test.nl", password="testpass123")
        response = self.client.post(
            "/account/herinnering/update/",
            data=json.dumps({"days": [0, 3, 4]}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.account.refresh_from_db()
        self.assertEqual(self.account.reminder_days, [0, 3, 4])

    def test_update_empty_list_clears_days(self) -> None:
        """Lege lijst wist alle herinneringsdagen."""
        self.account.reminder_days = [1, 2]
        self.account.save(update_fields=["reminder_days"])

        self.client.login(username="remind@test.nl", password="testpass123")
        response = self.client.post(
            "/account/herinnering/update/",
            data=json.dumps({"days": []}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.account.refresh_from_db()
        self.assertEqual(self.account.reminder_days, [])

    def test_update_invalid_day_rejected(self) -> None:
        """Ongeldige weekdag (>6) wordt afgewezen."""
        self.client.login(username="remind@test.nl", password="testpass123")
        response = self.client.post(
            "/account/herinnering/update/",
            data=json.dumps({"days": [0, 7]}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)

    def test_update_invalid_json_rejected(self) -> None:
        """Ongeldige JSON wordt afgewezen."""
        self.client.login(username="remind@test.nl", password="testpass123")
        response = self.client.post(
            "/account/herinnering/update/",
            data="not-json",
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)

    def test_update_requires_login(self) -> None:
        """Endpoint vereist authenticatie."""
        response = self.client.post(
            "/account/herinnering/update/",
            data=json.dumps({"days": [0]}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 302)

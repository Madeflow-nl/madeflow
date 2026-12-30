"""Tests for shop_profile (Mijn gegevens) page."""

from __future__ import annotations

from django.contrib.auth.models import User
from django.test import Client, override_settings

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase
from customers.models import Address, Customer
from products.models import PriceCategory


@override_settings(ROOT_URLCONF="shop.urls", ALLOWED_HOSTS=["*"])
class ShopProfileGetTests(MadeFlowTestCase):
    """GET /account/gegevens/ tests."""

    def setUp(self) -> None:
        super().setUp()
        # Create a shop customer + account (separate from the backoffice user)
        self.shop_user = User.objects.create_user(
            username="shopuser", email="shop@example.com", password="shoppass"
        )
        self.shop_customer = Customer.objects.create(
            tenant=self.tenant,
            name="Piet Bakker",
            email="shop@example.com",
            phone="0612345678",
        )
        self.account = CustomerAccount.objects.create(
            user=self.shop_user,
            customer=self.shop_customer,
            tenant=self.tenant,
            is_active=True,
        )
        self.shop_client = Client()
        self.shop_client.login(username="shopuser", password="shoppass")

    def test_get_shows_form(self) -> None:
        resp = self.shop_client.get("/account/gegevens/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Mijn gegevens")
        self.assertContains(resp, "Piet Bakker")
        self.assertContains(resp, "0612345678")

    def test_get_shows_email_readonly(self) -> None:
        resp = self.shop_client.get("/account/gegevens/")
        self.assertContains(resp, "shop@example.com")
        # Email should not be in an input field
        self.assertNotContains(resp, 'name="email"')

    def test_get_without_address_no_crash(self) -> None:
        """Customer without any addresses should render empty fields."""
        resp = self.shop_client.get("/account/gegevens/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'name="billing_address_1"')

    def test_get_with_addresses(self) -> None:
        Address.objects.create(
            customer=self.shop_customer,
            kind="billing",
            address_1="Kerkstraat 1",
            postcode="1234AB",
            city="Amsterdam",
        )
        Address.objects.create(
            customer=self.shop_customer,
            kind="shipping",
            address_1="Dorpsstraat 5",
            postcode="5678CD",
            city="Utrecht",
        )
        resp = self.shop_client.get("/account/gegevens/")
        self.assertContains(resp, "Kerkstraat 1")
        self.assertContains(resp, "1234AB")
        self.assertContains(resp, "Amsterdam")
        self.assertContains(resp, "Dorpsstraat 5")
        self.assertContains(resp, "5678CD")
        self.assertContains(resp, "Utrecht")

    def test_retail_hides_b2b_fields(self) -> None:
        """Retail customers should not see B2B input fields.

        Sinds COMMIT_4 staat Prijscategorie bovenaan in het Accountgegevens-
        blok voor alle klanten (verhuisd vanuit bestellingen.html). Alleen de
        B2B-INPUT-velden (company_name, vat_id, kvk_number) zijn verborgen
        voor retail.
        """
        resp = self.shop_client.get("/account/gegevens/")
        self.assertNotContains(resp, 'name="company_name"')
        self.assertNotContains(resp, 'name="vat_id"')
        self.assertNotContains(resp, 'name="kvk_number"')

    def test_b2b_shows_b2b_fields(self) -> None:
        """B2B customers should see company fields and account info."""
        b2b_cat, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="b2b",
            defaults={"name": "B2B", "display_incl_vat": False},
        )
        self.shop_customer.price_category = b2b_cat
        self.shop_customer.company_name = "Bakkerij BV"
        self.shop_customer.vat_id = "NL123456789B01"
        self.shop_customer.kvk_number = "12345678"
        self.shop_customer.save()
        resp = self.shop_client.get("/account/gegevens/")
        self.assertContains(resp, 'name="company_name"')
        self.assertContains(resp, "Bakkerij BV")
        self.assertContains(resp, "NL123456789B01")
        self.assertContains(resp, "12345678")
        self.assertContains(resp, "Prijscategorie")
        self.assertContains(resp, "B2B")

    def test_b2b_shows_payment_terms_when_on_account(self) -> None:
        b2b_cat, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="b2b",
            defaults={"name": "B2B", "display_incl_vat": False},
        )
        self.shop_customer.price_category = b2b_cat
        self.shop_customer.company_name = "Bakkerij BV"
        self.shop_customer.save()
        self.account.allows_on_account = True
        self.account.payment_term_days = 14
        self.account.save()
        resp = self.shop_client.get("/account/gegevens/")
        self.assertContains(resp, "Betaaltermijn")
        self.assertContains(resp, "14 dagen")

    def test_b2b_hides_payment_terms_when_not_on_account(self) -> None:
        b2b_cat, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="b2b",
            defaults={"name": "B2B", "display_incl_vat": False},
        )
        self.shop_customer.price_category = b2b_cat
        self.shop_customer.company_name = "Bakkerij BV"
        self.shop_customer.save()
        self.account.allows_on_account = False
        self.account.save()
        resp = self.shop_client.get("/account/gegevens/")
        self.assertNotContains(resp, "Betaaltermijn")


@override_settings(ROOT_URLCONF="shop.urls", ALLOWED_HOSTS=["*"])
class ShopProfileAccessTests(MadeFlowTestCase):
    """Access control tests for /account/gegevens/."""

    def test_anonymous_redirects_to_login(self) -> None:
        anon_client = Client()
        resp = anon_client.get("/account/gegevens/")
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/account/login/", resp["Location"])

    def test_user_without_account_redirects(self) -> None:
        """A User without a CustomerAccount should be redirected."""
        bare_user = User.objects.create_user(username="bareuser", password="barepass")
        bare_client = Client()
        bare_client.login(username="bareuser", password="barepass")
        resp = bare_client.get("/account/gegevens/")
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/account/login/", resp["Location"])

    def test_wrong_tenant_redirects(self) -> None:
        """Account from a different tenant should be redirected."""
        from core.models import Tenant

        other_tenant = Tenant.objects.create(
            name="Andere Bakkerij",
            slug="andere",
        )
        PriceCategory.objects.get_or_create(
            tenant=other_tenant, slug="retail", defaults={"name": "Retail"}
        )
        other_customer = Customer.objects.create(
            tenant=other_tenant, name="Other", email="other@example.com"
        )
        other_user = User.objects.create_user(username="otheruser", password="otherpass")
        CustomerAccount.objects.create(
            user=other_user,
            customer=other_customer,
            tenant=other_tenant,
            is_active=True,
        )
        other_client = Client()
        other_client.login(username="otheruser", password="otherpass")
        resp = other_client.get("/account/gegevens/")
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/account/login/", resp["Location"])


@override_settings(ROOT_URLCONF="shop.urls", ALLOWED_HOSTS=["*"])
class ShopProfilePostTests(MadeFlowTestCase):
    """POST /account/gegevens/ tests."""

    def setUp(self) -> None:
        super().setUp()
        self.shop_user = User.objects.create_user(
            username="shopuser", email="shop@example.com", password="shoppass"
        )
        self.shop_customer = Customer.objects.create(
            tenant=self.tenant,
            name="Piet Bakker",
            email="shop@example.com",
            phone="0612345678",
        )
        self.account = CustomerAccount.objects.create(
            user=self.shop_user,
            customer=self.shop_customer,
            tenant=self.tenant,
            is_active=True,
        )
        self.shop_client = Client()
        self.shop_client.login(username="shopuser", password="shoppass")

    def test_post_updates_name_and_phone(self) -> None:
        resp = self.shop_client.post(
            "/account/gegevens/",
            {
                "name": "Jan Bakker",
                "phone": "0687654321",
            },
        )
        self.assertEqual(resp.status_code, 200)
        self.shop_customer.refresh_from_db()
        self.assertEqual(self.shop_customer.name, "Jan Bakker")
        self.assertEqual(self.shop_customer.phone, "0687654321")

    def test_post_shows_success_message(self) -> None:
        resp = self.shop_client.post("/account/gegevens/", {"name": "Jan"})
        self.assertContains(resp, "Je gegevens zijn opgeslagen")

    def test_post_updates_billing_address(self) -> None:
        self.shop_client.post(
            "/account/gegevens/",
            {
                "name": "Piet Bakker",
                "billing_address_1": "Kerkstraat 1",
                "billing_postcode": "1234AB",
                "billing_city": "Amsterdam",
            },
        )
        billing = Address.objects.filter(customer=self.shop_customer, kind="billing").first()
        assert billing is not None
        self.assertEqual(billing.address_1, "Kerkstraat 1")
        self.assertEqual(billing.postcode, "1234AB")
        self.assertEqual(billing.city, "Amsterdam")

    def test_post_updates_shipping_address(self) -> None:
        self.shop_client.post(
            "/account/gegevens/",
            {
                "name": "Piet Bakker",
                "shipping_address_1": "Dorpsstraat 5",
                "shipping_postcode": "5678CD",
                "shipping_city": "Utrecht",
            },
        )
        shipping = Address.objects.filter(customer=self.shop_customer, kind="shipping").first()
        assert shipping is not None
        self.assertEqual(shipping.address_1, "Dorpsstraat 5")
        self.assertEqual(shipping.postcode, "5678CD")
        self.assertEqual(shipping.city, "Utrecht")

    def test_post_empty_address_deletes_existing(self) -> None:
        """Empty address fields should remove existing Address record."""
        Address.objects.create(
            customer=self.shop_customer,
            kind="billing",
            address_1="Kerkstraat 1",
            postcode="1234AB",
            city="Amsterdam",
        )
        self.shop_client.post(
            "/account/gegevens/",
            {
                "name": "Piet Bakker",
                "billing_address_1": "",
                "billing_postcode": "",
                "billing_city": "",
            },
        )
        self.assertFalse(
            Address.objects.filter(customer=self.shop_customer, kind="billing").exists()
        )

    def test_post_does_not_change_email(self) -> None:
        """Email should not be updated even if submitted."""
        self.shop_client.post(
            "/account/gegevens/",
            {
                "name": "Piet Bakker",
                "email": "hacker@evil.com",
            },
        )
        self.shop_customer.refresh_from_db()
        self.assertEqual(self.shop_customer.email, "shop@example.com")

    def test_post_retail_ignores_b2b_fields(self) -> None:
        """Retail customers should not be able to set B2B fields."""
        self.shop_client.post(
            "/account/gegevens/",
            {
                "name": "Piet Bakker",
                "company_name": "Evil Corp",
                "vat_id": "NL999",
                "kvk_number": "99999",
            },
        )
        self.shop_customer.refresh_from_db()
        self.assertEqual(self.shop_customer.company_name, "")
        self.assertEqual(self.shop_customer.vat_id, "")
        self.assertEqual(self.shop_customer.kvk_number, "")

    def test_post_b2b_updates_company_fields(self) -> None:
        """B2B customers can update their company fields."""
        b2b_cat, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="b2b",
            defaults={"name": "B2B", "display_incl_vat": False},
        )
        self.shop_customer.price_category = b2b_cat
        self.shop_customer.company_name = "Oud BV"
        self.shop_customer.save()
        self.shop_client.post(
            "/account/gegevens/",
            {
                "name": "Piet Bakker",
                "company_name": "Nieuw BV",
                "vat_id": "NL987654321B01",
                "kvk_number": "87654321",
            },
        )
        self.shop_customer.refresh_from_db()
        self.assertEqual(self.shop_customer.company_name, "Nieuw BV")
        self.assertEqual(self.shop_customer.vat_id, "NL987654321B01")
        self.assertEqual(self.shop_customer.kvk_number, "87654321")

    def test_post_empty_name_keeps_old_name(self) -> None:
        """Name is required — empty name should not clear it."""
        self.shop_client.post("/account/gegevens/", {"name": ""})
        self.shop_customer.refresh_from_db()
        self.assertEqual(self.shop_customer.name, "Piet Bakker")


@override_settings(ROOT_URLCONF="shop.urls", ALLOWED_HOSTS=["*"])
class ShopProfileAccountInfoBlockTests(MadeFlowTestCase):
    """COMMIT_4: accountgegevens-blok verhuisd naar gegevens.html bovenaan."""

    def setUp(self) -> None:
        super().setUp()
        self.shop_user = User.objects.create_user(
            username="shopuser", email="shop@example.com", password="shoppass"
        )
        self.shop_customer = Customer.objects.create(
            tenant=self.tenant, name="Piet Bakker", email="shop@example.com"
        )
        self.account = CustomerAccount.objects.create(
            user=self.shop_user, customer=self.shop_customer, tenant=self.tenant, is_active=True
        )
        self.shop_client = Client()
        self.shop_client.login(username="shopuser", password="shoppass")

    def test_context_has_all_account_keys(self) -> None:
        resp = self.shop_client.get("/account/gegevens/")
        ctx = resp.context
        self.assertEqual(ctx["account_name"], "Piet Bakker")
        self.assertEqual(ctx["account_email"], "shop@example.com")
        self.assertEqual(ctx["account_price_category"], "Retail")
        self.assertEqual(ctx["account_payment_term_days"], self.account.payment_term_days)
        self.assertFalse(ctx["account_allows_on_account"])

    def test_section_renders_naam_email_categorie(self) -> None:
        resp = self.shop_client.get("/account/gegevens/")
        self.assertContains(resp, ">Accountgegevens<")
        self.assertContains(resp, "Piet Bakker")
        self.assertContains(resp, "shop@example.com")
        self.assertContains(resp, "Retail")

    def test_betaaltermijn_toggles_on_allows_on_account(self) -> None:
        resp = self.shop_client.get("/account/gegevens/")
        self.assertNotContains(resp, "Betaaltermijn")
        self.account.allows_on_account = True
        self.account.payment_term_days = 14
        self.account.save()
        resp = self.shop_client.get("/account/gegevens/")
        self.assertContains(resp, "Betaaltermijn")
        self.assertContains(resp, "14 dagen")

    def test_email_falls_back_to_customer_email(self) -> None:
        self.shop_user.email = ""
        self.shop_user.save()
        self.shop_customer.email = "fallback@example.com"
        self.shop_customer.save()
        resp = self.shop_client.get("/account/gegevens/")
        self.assertEqual(resp.context["account_email"], "fallback@example.com")
        self.assertContains(resp, "fallback@example.com")

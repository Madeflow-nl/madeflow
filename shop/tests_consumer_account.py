from __future__ import annotations

import json
from decimal import Decimal

from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.models import CustomerAccount
from accounts.services import create_consumer_account
from core.models import Tenant
from core.test_utils import delete_all_tenants
from customers.models import Customer
from orders.models import Order
from products.models import PriceCategory


@override_settings(ALLOWED_HOSTS=["*"])
class CreateConsumerAccountServiceTest(TestCase):
    def setUp(self) -> None:
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            domain_verified=True, id=1, name="Bakkerij", slug="bakkerij", domain="bakkerij.nl"
        )
        PriceCategory.objects.create(tenant=self.tenant, name="Retail", slug="retail")
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Jan de Bakker", email="jan@example.com"
        )

    def test_happy_path(self) -> None:
        account = create_consumer_account(
            customer=self.customer, password="TestWachtwoord123!", tenant=self.tenant
        )
        self.assertEqual(account.customer, self.customer)
        self.assertEqual(account.tenant, self.tenant)
        self.assertEqual(account.user.username, "jan@example.com")
        self.assertEqual(account.user.email, "jan@example.com")
        self.assertTrue(account.user.check_password("TestWachtwoord123!"))
        self.assertFalse(account.allows_on_account)

    def test_retail_customer_gets_manual_invoice_frequency(self) -> None:
        """Consumer (retail) account should get invoice_frequency='manual'."""
        self.customer.price_category = PriceCategory.objects.get(tenant=self.tenant, slug="retail")
        self.customer.save()
        account = create_consumer_account(
            customer=self.customer, password="TestWachtwoord123!", tenant=self.tenant
        )
        self.assertEqual(account.invoice_frequency, "manual")

    def test_email_already_in_use(self) -> None:
        User.objects.create_user(username="jan@example.com", password="old")
        with self.assertRaises(ValueError) as ctx:
            create_consumer_account(
                customer=self.customer, password="TestWachtwoord123!", tenant=self.tenant
            )
        self.assertIn("al een account", str(ctx.exception))

    def test_account_already_exists(self) -> None:
        user = User.objects.create_user(
            username="other@example.com", email="other@example.com", password="pw"
        )
        CustomerAccount.objects.create(user=user, customer=self.customer, tenant=self.tenant)
        with self.assertRaises(ValueError) as ctx:
            create_consumer_account(
                customer=self.customer, password="TestWachtwoord123!", tenant=self.tenant
            )
        self.assertIn("al een account", str(ctx.exception))


@override_settings(ALLOWED_HOSTS=["*"])
class CreateConsumerAccountViewTest(TestCase):
    def setUp(self) -> None:
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            domain_verified=True, id=1, name="Bakkerij", slug="bakkerij", domain="bakkerij.nl"
        )
        PriceCategory.objects.create(tenant=self.tenant, name="Retail", slug="retail")
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Jan de Bakker", email="jan@example.com"
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("25.00"),
        )
        self.plain_token = self.order.set_tracking_token()
        self.order.save()
        self.url = f"/bevestiging/{self.plain_token}/account/"

    def test_aanvraag_mailt_uitnodiging_en_logt_niet_in(self) -> None:
        """Sinds R1: de POST maakt geen account en logt niemand in, hij mailt."""
        resp = self.client.post(self.url, HTTP_HOST="bakkerij.nl")

        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["ok"])
        self.assertFalse(
            CustomerAccount.objects.filter(customer=self.customer, tenant=self.tenant).exists()
        )
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["jan@example.com"])

    @override_settings(ROOT_URLCONF="shop.urls")
    def test_redirect_url_contains_correct_suggested_day(self) -> None:
        """De welkom-redirect (nu na het zetten van het wachtwoord) blijft gelijk."""
        from accounts.services import DUTCH_DAYS
        from accounts.services.consumer_invite import consumer_welcome_redirect_url

        self.order.refresh_from_db()
        expected_day = (self.order.created_at.weekday() - 2) % 7
        url = consumer_welcome_redirect_url(self.order)
        self.assertIn(f"dag={expected_day}", url)
        self.assertIn(f"dagnaam={DUTCH_DAYS[expected_day]}", url)

    def test_meegestuurd_wachtwoord_wordt_genegeerd(self) -> None:
        """Een wachtwoord in de body wordt niet gezet (ook geen zwak wachtwoord)."""
        resp = self.client.post(
            self.url,
            data=json.dumps({"password": "123"}),
            content_type="application/json",
            HTTP_HOST="bakkerij.nl",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(User.objects.filter(username="jan@example.com").exists())

    def test_bestaand_emailadres_geeft_neutrale_respons(self) -> None:
        """Geen 409-orakel meer: bestaand account levert dezelfde 200."""
        User.objects.create_user(username="jan@example.com", password="old")
        resp = self.client.post(self.url, HTTP_HOST="bakkerij.nl")

        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["ok"])
        self.assertNotIn("login_url", resp.json())
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_invalid_tracking_token_returns_404(self) -> None:
        resp = self.client.post(
            "/bevestiging/00000000-0000-0000-0000-000000000000/account/",
            HTTP_HOST="bakkerij.nl",
        )
        self.assertEqual(resp.status_code, 404)

    def test_get_not_allowed(self) -> None:
        resp = self.client.get(self.url, HTTP_HOST="bakkerij.nl")
        self.assertEqual(resp.status_code, 405)


@override_settings(ALLOWED_HOSTS=["*"])
class ConfirmationAccountContextTest(TestCase):
    def setUp(self) -> None:
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            domain_verified=True, id=1, name="Bakkerij", slug="bakkerij", domain="bakkerij.nl"
        )
        PriceCategory.objects.create(tenant=self.tenant, name="Retail", slug="retail")
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Jan de Bakker", email="jan@example.com"
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("25.00"),
        )
        self.plain_token = self.order.set_tracking_token()
        self.order.save()

    def test_has_account_false_when_no_account(self) -> None:
        resp = self.client.get(
            f"/bevestiging/{self.plain_token}/",
            HTTP_HOST="bakkerij.nl",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.context["has_account"])

    def test_has_account_true_when_account_exists(self) -> None:
        user = User.objects.create_user(
            username="jan@example.com", email="jan@example.com", password="pw"
        )
        CustomerAccount.objects.create(user=user, customer=self.customer, tenant=self.tenant)
        resp = self.client.get(
            f"/bevestiging/{self.plain_token}/",
            HTTP_HOST="bakkerij.nl",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.context["has_account"])

    def test_create_account_url_in_context(self) -> None:
        resp = self.client.get(
            f"/bevestiging/{self.plain_token}/",
            HTTP_HOST="bakkerij.nl",
        )
        self.assertIn("/account/", resp.context["create_account_url"])

    def test_account_block_visible_when_no_account(self) -> None:
        resp = self.client.get(
            f"/bevestiging/{self.plain_token}/",
            HTTP_HOST="bakkerij.nl",
        )
        self.assertContains(resp, "account-blok")
        self.assertContains(resp, "Bewaar je bestelling")

    def test_account_block_shows_exists_when_account(self) -> None:
        user = User.objects.create_user(
            username="jan@example.com", email="jan@example.com", password="pw"
        )
        CustomerAccount.objects.create(user=user, customer=self.customer, tenant=self.tenant)
        resp = self.client.get(
            f"/bevestiging/{self.plain_token}/",
            HTTP_HOST="bakkerij.nl",
        )
        self.assertContains(resp, "account-blok")
        # Template renders exists state default
        self.assertContains(resp, "exists")

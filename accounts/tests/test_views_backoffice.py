from __future__ import annotations

import datetime
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import CustomerAccount
from core.models import Tenant, TenantStaff
from customers.models import Customer
from orders.models import Order
from products.models import PriceCategory


class AccountListRedirectTest(TestCase):
    """COMMIT_7: oude /klanten/accounts/ URL redirect 301 naar klantenlijst-tab."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail"}
        )
        self.staff = User.objects.create_user(username="staff", password="test1234", is_staff=True)
        TenantStaff.objects.create(user=self.staff, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="staff", password="test1234")

    def test_old_account_list_url_redirects_to_customer_list_with_tab(self) -> None:
        response = self.client.get(reverse("accounts:list"))
        self.assertEqual(response.status_code, 301)
        target = reverse("customers:list") + "?tab=met-login"
        self.assertEqual(response["Location"], target)


class AccountEditRedirectTest(TestCase):
    """COMMIT_7: oude /klanten/accounts/<pk>/bewerken/ URL redirect 301 naar klantprofiel."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail"}
        )
        self.staff = User.objects.create_user(username="staff", password="test1234", is_staff=True)
        TenantStaff.objects.create(user=self.staff, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="staff", password="test1234")
        self.user = User.objects.create_user(username="edit@x.nl", email="edit@x.nl")
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="X", email="edit@x.nl", price_category=retail
        )
        self.account = CustomerAccount.objects.create(
            user=self.user, customer=self.customer, tenant=self.tenant
        )

    def test_old_account_edit_url_redirects_to_customer_detail_with_anchor(self) -> None:
        response = self.client.get(reverse("accounts:edit", args=[self.account.pk]))
        self.assertEqual(response.status_code, 301)
        # PLAN_KLANTPROFIEL_TABS COMMIT_5: redirect-target krijgt ?tab=instellingen
        # zodat de Instellingen-tab geopend wordt waar het #account-blok zit.
        expected = (
            reverse("customers:detail", args=[self.customer.pk]) + "?tab=instellingen#account"
        )
        self.assertEqual(response["Location"], expected)

    def test_old_account_edit_cross_tenant_returns_404(self) -> None:
        other_tenant = Tenant.objects.create(name="Andere", slug="andere-acc7")
        PriceCategory.objects.get_or_create(
            tenant=other_tenant, slug="retail", defaults={"name": "Retail"}
        )
        other_user = User.objects.create_user(username="other@x.nl", email="other@x.nl")
        other_cust = Customer.objects.create(tenant=other_tenant, name="Y", email="other@x.nl")
        other_account = CustomerAccount.objects.create(
            user=other_user, customer=other_cust, tenant=other_tenant
        )
        response = self.client.get(reverse("accounts:edit", args=[other_account.pk]))
        self.assertEqual(response.status_code, 404)


class AccountToggleViewTest(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail"}
        )
        self.staff = User.objects.create_user(username="staff", password="test1234", is_staff=True)
        TenantStaff.objects.create(user=self.staff, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="staff", password="test1234")
        self.user = User.objects.create_user(username="toggle@test.com", email="toggle@test.com")
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Toggle Klant",
            email="toggle@test.com",
            price_category=self.retail,
        )
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
        )

    def test_toggle_deactivate(self) -> None:
        response = self.client.post(reverse("accounts:toggle", args=[self.account.pk]))
        self.assertRedirects(response, reverse("customers:detail", args=[self.customer.pk]))
        self.account.refresh_from_db()
        self.assertFalse(self.account.is_active)

    def test_toggle_activate(self) -> None:
        self.account.is_active = False
        self.account.save(update_fields=["is_active"])
        response = self.client.post(reverse("accounts:toggle", args=[self.account.pk]))
        self.assertRedirects(response, reverse("customers:detail", args=[self.customer.pk]))
        self.account.refresh_from_db()
        self.assertTrue(self.account.is_active)

    def test_toggle_get_not_allowed(self) -> None:
        response = self.client.get(reverse("accounts:toggle", args=[self.account.pk]))
        self.assertEqual(response.status_code, 405)


class AccountSendPasswordLinkViewTest(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail"}
        )
        self.staff = User.objects.create_user(username="staff", password="test1234", is_staff=True)
        TenantStaff.objects.create(user=self.staff, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="staff", password="test1234")
        self.user = User.objects.create_user(username="link@test.com", email="link@test.com")
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Link Klant", email="link@test.com", price_category=self.retail
        )
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
        )

    @patch("accounts.views.backoffice_crud.send_password_link", return_value=True)
    def test_post_sends_link_and_redirects(self, mock_send: Any) -> None:
        response = self.client.post(reverse("accounts:send_password_link", args=[self.account.pk]))
        self.assertRedirects(
            response,
            reverse("customers:detail", args=[self.account.customer_id]),
        )
        mock_send.assert_called_once_with(self.account)

    @patch("accounts.views.backoffice_crud.send_password_link", return_value=True)
    def test_post_shows_toast(self, mock_send: Any) -> None:
        response = self.client.post(
            reverse("accounts:send_password_link", args=[self.account.pk]),
            follow=True,
        )
        # Hyphen is JS-escaped by Django's escapejs filter in the toast script
        self.assertContains(response, "Wachtwoord\\u002Dlink verstuurd naar link@test.com")

    def test_get_not_allowed(self) -> None:
        response = self.client.get(reverse("accounts:send_password_link", args=[self.account.pk]))
        self.assertEqual(response.status_code, 405)


class SendPasswordLinkServiceTest(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail"}
        )
        self.user = User.objects.create_user(username="svc@test.com", email="svc@test.com")
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Service Klant",
            email="svc@test.com",
            price_category=self.retail,
        )
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
        )

    @patch("accounts.services.send_email", return_value=True)
    def test_send_password_link_calls_send_email(self, mock_send: Any) -> None:
        from accounts.services import send_password_link as spl

        result = spl(self.account)
        self.assertTrue(result)
        mock_send.assert_called_once()
        kwargs = mock_send.call_args[1]
        self.assertEqual(kwargs["recipient_email"], "svc@test.com")
        self.assertIn("wachtwoord-instellen", kwargs["context"]["password_set_url"])

    @patch("accounts.services.send_email", return_value=True)
    def test_send_password_link_custom_subject(self, mock_send: Any) -> None:
        from accounts.services import send_password_link as spl

        spl(self.account, subject="Wachtwoord herstellen")
        kwargs = mock_send.call_args[1]
        self.assertEqual(kwargs["context"]["subject"], "Wachtwoord herstellen")

    @patch("accounts.services.send_email", return_value=True)
    def test_send_account_welcome_email_uses_send_password_link(self, mock_send: Any) -> None:
        from accounts.services import send_account_welcome_email as swe

        result = swe(self.account)
        self.assertTrue(result)
        mock_send.assert_called_once()
        kwargs = mock_send.call_args[1]
        self.assertIn("Welkom bij", kwargs["context"]["subject"])


class AccountListApiTest(TestCase):
    """Tests for the account list JSON API."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail"}
        )
        self.staff = User.objects.create_user(username="staff", password="test1234", is_staff=True)
        TenantStaff.objects.create(user=self.staff, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="staff", password="test1234")

        self.shop_user = User.objects.create_user(username="ann@test.com", email="ann@test.com")
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Annotatie Klant",
            email="ann@test.com",
            price_category=self.retail,
        )
        self.account = CustomerAccount.objects.create(
            user=self.shop_user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
            allows_on_account=True,
        )
        self.url = reverse("accounts:account_list_api")

    def _create_order(self, **kwargs: Any) -> Order:
        defaults: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "completed",
            "payment_method": "on_account",
            "total": Decimal("100.00"),
            "total_tax": Decimal("9.00"),
            "fulfilment_type": "pickup",
            "order_date": timezone.now(),
            "pickup_date": datetime.date(2026, 3, 1),
            "invoice_status": "",
        }
        defaults.update(kwargs)
        return Order.objects.create(**defaults)

    def test_json_structure(self) -> None:
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("items", data)
        self.assertIn("counts", data)
        self.assertIn("total", data)
        for key in ("all", "active", "inactive"):
            self.assertIn(key, data["counts"])

    def test_items_fields(self) -> None:
        response = self.client.get(self.url)
        data = response.json()
        self.assertEqual(len(data["items"]), 1)
        item = data["items"][0]
        expected_fields = {
            "id",
            "customer_name",
            "customer_email",
            "customer_phone",
            "customer_id",
            "price_category_name",
            "price_category_id",
            "price_category_slug",
            "allows_on_account",
            "is_active",
            "payment_term_days",
            "reminder_days",
            "auto_send_invoice",
            "outstanding_amount",
            "last_order_date",
            "invoice_frequency",
            "invoice_frequency_display",
            "next_invoice_date",
        }
        self.assertEqual(set(item.keys()), expected_fields)

    def test_price_category_slug_in_response(self) -> None:
        """API returns price_category_slug for retail badge hiding."""
        response = self.client.get(self.url)
        item = response.json()["items"][0]
        self.assertEqual(item["price_category_slug"], "retail")

    def test_search_by_name(self) -> None:
        response = self.client.get(self.url, {"search": "Annotatie"})
        self.assertEqual(response.json()["total"], 1)

        response = self.client.get(self.url, {"search": "Onbekend"})
        self.assertEqual(response.json()["total"], 0)

    def test_search_by_email(self) -> None:
        response = self.client.get(self.url, {"search": "ann@test"})
        self.assertEqual(response.json()["total"], 1)

    def test_tab_active(self) -> None:
        response = self.client.get(self.url, {"tab": "active"})
        data = response.json()
        self.assertEqual(data["total"], 1)
        # Counts stay the same regardless of tab
        self.assertEqual(data["counts"]["all"], 1)

    def test_tab_inactive(self) -> None:
        response = self.client.get(self.url, {"tab": "inactive"})
        data = response.json()
        self.assertEqual(data["total"], 0)

    def test_outstanding_amount(self) -> None:
        """on_account orders with empty/open/overdue invoice_status count."""
        self._create_order(total=Decimal("50.00"), invoice_status="")
        self._create_order(total=Decimal("30.00"), invoice_status="open")
        self._create_order(total=Decimal("20.00"), invoice_status="overdue")
        self._create_order(total=Decimal("999.00"), invoice_status="paid")

        response = self.client.get(self.url)
        item = response.json()["items"][0]
        self.assertEqual(item["outstanding_amount"], "100.00")

    def test_outstanding_invoice_open_non_on_account(self) -> None:
        """invoice_status='open' counts regardless of payment_method."""
        self._create_order(
            total=Decimal("75.00"),
            payment_method="mollie",
            invoice_status="open",
        )
        response = self.client.get(self.url)
        item = response.json()["items"][0]
        self.assertEqual(item["outstanding_amount"], "75.00")

    def test_last_order_date(self) -> None:
        self._create_order(pickup_date=datetime.date(2026, 1, 15))
        self._create_order(pickup_date=datetime.date(2026, 3, 1))
        self._create_order(pickup_date=datetime.date(2026, 2, 10))

        response = self.client.get(self.url)
        item = response.json()["items"][0]
        self.assertEqual(item["last_order_date"], "2026-03-01")

    def test_date_range_filter(self) -> None:
        self._create_order(
            pickup_date=datetime.date(2026, 1, 10),
            total=Decimal("50.00"),
            invoice_status="open",
        )
        self._create_order(
            pickup_date=datetime.date(2026, 3, 5),
            total=Decimal("80.00"),
            invoice_status="open",
        )

        response = self.client.get(self.url, {"start_date": "2026-03-01", "end_date": "2026-03-31"})
        item = response.json()["items"][0]
        self.assertEqual(item["outstanding_amount"], "80.00")
        self.assertEqual(item["last_order_date"], "2026-03-05")

    def test_sort_asc_desc(self) -> None:
        user2 = User.objects.create_user(username="bbb@test.com", email="bbb@test.com")
        customer2 = Customer.objects.create(
            tenant=self.tenant, name="Bakker Bert", email="bbb@test.com", price_category=self.retail
        )
        CustomerAccount.objects.create(
            user=user2,
            customer=customer2,
            tenant=self.tenant,
            is_active=True,
        )

        response = self.client.get(self.url, {"sort": "customer_name", "order": "asc"})
        names = [i["customer_name"] for i in response.json()["items"]]
        self.assertEqual(names, sorted(names))

        response = self.client.get(self.url, {"sort": "customer_name", "order": "desc"})
        names = [i["customer_name"] for i in response.json()["items"]]
        self.assertEqual(names, sorted(names, reverse=True))

    def test_sort_invalid_key(self) -> None:
        """Invalid sort key falls back to customer_name without error."""
        response = self.client.get(self.url, {"sort": "hacked"})
        self.assertEqual(response.status_code, 200)

    def test_pagination(self) -> None:
        response = self.client.get(self.url, {"limit": "1", "offset": "0"})
        data = response.json()
        self.assertEqual(len(data["items"]), 1)

        response = self.client.get(self.url, {"limit": "1", "offset": "1"})
        data = response.json()
        self.assertEqual(len(data["items"]), 0)

    def test_requires_login(self) -> None:
        self.client.logout()
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 302)

    def test_invoice_frequency_fields(self) -> None:
        """API returns invoice_frequency, display label, and next_invoice_date."""
        # First change frequency (triggers recalc), then override date
        self.account.invoice_frequency = "weekly"
        self.account.save()
        # Override next_invoice_date after freq change
        CustomerAccount.objects.filter(pk=self.account.pk).update(
            next_invoice_date=datetime.date(2026, 3, 24)
        )

        response = self.client.get(self.url)
        item = response.json()["items"][0]
        self.assertEqual(item["invoice_frequency"], "weekly")
        self.assertEqual(item["invoice_frequency_display"], "Wekelijks")
        self.assertEqual(item["next_invoice_date"], "2026-03-24")

    def test_invoice_frequency_null_next_date(self) -> None:
        """next_invoice_date returns null when not set."""
        response = self.client.get(self.url)
        item = response.json()["items"][0]
        self.assertEqual(item["invoice_frequency"], "monthly")
        self.assertEqual(item["invoice_frequency_display"], "Maandelijks")
        self.assertIsNone(item["next_invoice_date"])

    def test_sort_by_invoice_frequency(self) -> None:
        user2 = User.objects.create_user(username="freq@test.com", email="freq@test.com")
        customer2 = Customer.objects.create(
            tenant=self.tenant, name="Freq Klant", email="freq@test.com", price_category=self.retail
        )
        CustomerAccount.objects.create(
            user=user2,
            customer=customer2,
            tenant=self.tenant,
            is_active=True,
            invoice_frequency="weekly",
        )

        response = self.client.get(self.url, {"sort": "invoice_frequency", "order": "asc"})
        self.assertEqual(response.status_code, 200)
        items = response.json()["items"]
        freqs = [i["invoice_frequency"] for i in items]
        self.assertEqual(freqs, sorted(freqs))

    def test_sort_by_next_invoice_date(self) -> None:
        self.account.next_invoice_date = datetime.date(2026, 4, 1)
        self.account.save(update_fields=["next_invoice_date"])

        user2 = User.objects.create_user(username="nid@test.com", email="nid@test.com")
        customer2 = Customer.objects.create(
            tenant=self.tenant, name="NID Klant", email="nid@test.com", price_category=self.retail
        )
        CustomerAccount.objects.create(
            user=user2,
            customer=customer2,
            tenant=self.tenant,
            is_active=True,
            next_invoice_date=datetime.date(2026, 3, 20),
        )

        response = self.client.get(self.url, {"sort": "next_invoice_date", "order": "asc"})
        self.assertEqual(response.status_code, 200)
        items = response.json()["items"]
        # null sorts first in asc, then 2026-03-20, then 2026-04-01
        self.assertEqual(items[0]["next_invoice_date"], "2026-03-20")
        self.assertEqual(items[1]["next_invoice_date"], "2026-04-01")


class AccountDetailApiTest(TestCase):
    """Tests for the account detail JSON API (QuickView)."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail"}
        )
        self.staff = User.objects.create_user(username="staff", password="test1234", is_staff=True)
        TenantStaff.objects.create(user=self.staff, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="staff", password="test1234")

        self.shop_user = User.objects.create_user(username="det@test.com", email="det@test.com")
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Detail Klant",
            email="det@test.com",
            price_category=self.retail,
        )
        self.account = CustomerAccount.objects.create(
            user=self.shop_user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
            allows_on_account=True,
        )
        self.url = reverse("accounts:account_detail_api", args=[self.account.pk])

    def _create_order(self, **kwargs: Any) -> Order:
        defaults: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "completed",
            "payment_method": "on_account",
            "total": Decimal("100.00"),
            "total_tax": Decimal("9.00"),
            "fulfilment_type": "pickup",
            "order_date": timezone.now(),
            "pickup_date": datetime.date(2026, 3, 1),
            "invoice_status": "",
        }
        defaults.update(kwargs)
        return Order.objects.create(**defaults)

    def test_returns_account_info(self) -> None:
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        expected_fields = {
            "id",
            "customer_id",
            "customer_name",
            "customer_email",
            "customer_phone",
            "price_category_name",
            "allows_on_account",
            "is_active",
            "payment_term_days",
            "auto_send_invoice",
            "reminder_days",
            "outstanding_amount",
            "recent_orders",
            "customer_profile_url",
            "edit_url",
            "orders_url",
        }
        self.assertEqual(set(data.keys()), expected_fields)
        self.assertEqual(data["customer_name"], "Detail Klant")

    def test_recent_orders_max_5(self) -> None:
        for i in range(7):
            self._create_order(pickup_date=datetime.date(2026, 1, 1) + datetime.timedelta(days=i))
        response = self.client.get(self.url)
        data = response.json()
        self.assertEqual(len(data["recent_orders"]), 5)

    def test_outstanding_amount(self) -> None:
        self._create_order(total=Decimal("50.00"), invoice_status="open")
        self._create_order(total=Decimal("30.00"), invoice_status="")
        self._create_order(total=Decimal("200.00"), invoice_status="paid")

        response = self.client.get(self.url)
        data = response.json()
        self.assertEqual(data["outstanding_amount"], "80.00")

    def test_404_nonexistent(self) -> None:
        url = reverse("accounts:account_detail_api", args=[99999])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)

    def test_requires_login(self) -> None:
        self.client.logout()
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 302)

    def test_quickview_api_includes_customer_profile_url(self) -> None:
        """COMMIT_8: response heeft customer_profile_url wijzend naar klantprofiel."""
        response = self.client.get(self.url)
        data = response.json()
        self.assertIn("customer_profile_url", data)
        expected = reverse("customers:detail", args=[self.account.customer_id])
        self.assertEqual(data["customer_profile_url"], expected)

    def test_quickview_api_url_uses_customer_id_not_account_pk(self) -> None:
        """customer_profile_url moet customer.pk gebruiken, niet account.pk."""
        response = self.client.get(self.url)
        data = response.json()
        self.assertIn(f"/customers/{self.account.customer_id}/", data["customer_profile_url"])
        # account.pk en customer.pk zijn verschillende getallen in deze fixture
        if self.account.pk != self.account.customer_id:
            self.assertNotIn(f"/customers/{self.account.pk}/", data["customer_profile_url"])

    def test_quickview_api_includes_account_status_fields(self) -> None:
        """Status-velden voor de QuickView body-sectie (Account / Op rekening / Openstaand)."""
        response = self.client.get(self.url)
        data = response.json()
        for key in ("is_active", "allows_on_account", "outstanding_amount"):
            self.assertIn(key, data)

    def test_quickview_api_url_is_tenant_consistent(self) -> None:
        """customer_profile_url verwijst naar customer van dezelfde tenant (geen lek)."""
        other_tenant = Tenant.objects.create(name="Andere", slug="andere-qv")
        PriceCategory.objects.get_or_create(
            tenant=other_tenant, slug="retail", defaults={"name": "Retail"}
        )
        other_user = User.objects.create_user(username="other-qv@x.nl", email="other-qv@x.nl")
        other_cust = Customer.objects.create(
            tenant=other_tenant, name="OtherQV", email="other-qv@x.nl"
        )
        other_account = CustomerAccount.objects.create(
            user=other_user, customer=other_cust, tenant=other_tenant
        )
        url = reverse("accounts:account_detail_api", args=[other_account.pk])
        # Onze logged-in user staat alleen bij self.tenant: 404 voor cross-tenant.
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)

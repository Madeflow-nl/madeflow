"""Tests for role-based view access guards and sidebar filtering."""

from __future__ import annotations

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse

from core.models import Tenant, TenantStaff


def _make_user(username: str, tenant: Tenant, role: str) -> User:
    """Create a user with a TenantStaff record at the given role."""
    user = User.objects.create_user(username=username, password="testpass")
    TenantStaff.objects.create(user=user, tenant=tenant, role=role)
    return user


class RoleViewAccessTests(TestCase):
    """Test that views enforce minimum role requirements."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.superuser = User.objects.create_superuser(
            username="super", password="testpass", email="super@test.nl"
        )
        self.owner = _make_user("owner", self.tenant, TenantStaff.ROLE_OWNER)
        self.baker = _make_user("baker", self.tenant, TenantStaff.ROLE_BAKER)
        self.employee = _make_user("employee", self.tenant, TenantStaff.ROLE_EMPLOYEE)
        self.cashier = _make_user("cashier", self.tenant, TenantStaff.ROLE_CASHIER)
        self.client = Client()

    def _get(self, url: str) -> int:
        return self.client.get(url).status_code

    # --- Owner-only views (level 40) ---

    def test_owner_can_access_settings(self) -> None:
        self.client.force_login(self.owner)
        self.assertEqual(self._get(reverse("core:settings")), 200)

    def test_baker_cannot_access_settings(self) -> None:
        self.client.force_login(self.baker)
        self.assertEqual(self._get(reverse("core:settings")), 403)

    def test_employee_cannot_access_settings(self) -> None:
        self.client.force_login(self.employee)
        self.assertEqual(self._get(reverse("core:settings")), 403)

    def test_cashier_cannot_access_settings(self) -> None:
        self.client.force_login(self.cashier)
        self.assertEqual(self._get(reverse("core:settings")), 403)

    # --- Baker views (level 30) ---

    def test_baker_can_access_product_list(self) -> None:
        self.client.force_login(self.baker)
        self.assertEqual(self._get(reverse("products:list")), 200)

    def test_employee_cannot_access_product_list(self) -> None:
        self.client.force_login(self.employee)
        self.assertEqual(self._get(reverse("products:list")), 403)

    def test_cashier_cannot_access_product_list(self) -> None:
        self.client.force_login(self.cashier)
        self.assertEqual(self._get(reverse("products:list")), 403)

    # --- Employee views (level 20) ---

    def test_employee_can_access_order_list(self) -> None:
        self.client.force_login(self.employee)
        self.assertEqual(self._get(reverse("orders:list")), 200)

    def test_cashier_can_access_order_list(self) -> None:
        """Order list is cashier-level (read-only reference)."""
        self.client.force_login(self.cashier)
        self.assertEqual(self._get(reverse("orders:list")), 200)

    def test_employee_can_access_customer_list(self) -> None:
        self.client.force_login(self.employee)
        self.assertEqual(self._get(reverse("customers:list")), 200)

    def test_cashier_cannot_access_customer_list(self) -> None:
        self.client.force_login(self.cashier)
        self.assertEqual(self._get(reverse("customers:list")), 403)

    # --- Cashier views (level 10) ---

    def test_cashier_can_access_kassa(self) -> None:
        self.client.force_login(self.cashier)
        self.assertEqual(self._get(reverse("orders:create")), 200)

    # --- Superuser bypasses all ---

    def test_superuser_can_access_settings(self) -> None:
        self.client.force_login(self.superuser)
        self.assertEqual(self._get(reverse("core:settings")), 200)

    def test_superuser_can_access_product_list(self) -> None:
        self.client.force_login(self.superuser)
        self.assertEqual(self._get(reverse("products:list")), 200)

    def test_superuser_can_access_order_list(self) -> None:
        self.client.force_login(self.superuser)
        self.assertEqual(self._get(reverse("orders:list")), 200)

    # --- No TenantStaff = no access ---

    def test_user_without_staff_record_denied(self) -> None:
        user = User.objects.create_user(username="nostaff", password="testpass")
        self.client.force_login(user)
        self.assertIn(self._get(reverse("orders:list")), (302, 403))


class SidebarContentTests(TestCase):
    """Test that sidebar navigation is filtered by staff_level."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.client = Client()

    def _sidebar_html(self, role: str) -> str:
        user = _make_user(f"side_{role}", self.tenant, role)
        self.client.force_login(user)
        resp = self.client.get(reverse("orders:create"))
        return resp.content.decode()

    def test_cashier_sees_bestellingen(self) -> None:
        html = self._sidebar_html(TenantStaff.ROLE_CASHIER)
        self.assertIn("Nieuwe bestelling", html)

    def test_cashier_does_not_see_producten_sidebar_link(self) -> None:
        html = self._sidebar_html(TenantStaff.ROLE_CASHIER)
        self.assertNotIn('href="/products/"', html)

    def test_cashier_does_not_see_instellingen(self) -> None:
        html = self._sidebar_html(TenantStaff.ROLE_CASHIER)
        self.assertNotIn("Instellingen", html)

    def test_employee_sees_bestellingen(self) -> None:
        html = self._sidebar_html(TenantStaff.ROLE_EMPLOYEE)
        # Employee can't access kassa (order create) — use dashboard or order list instead
        resp = self.client.get(reverse("orders:list"))
        html = resp.content.decode()
        self.assertIn("Bestellingen", html)

    def test_employee_does_not_see_producten_sidebar_link(self) -> None:
        resp = self.client.get(reverse("orders:list"))
        html = resp.content.decode()
        self.assertNotIn('href="/products/"', html)

    def test_baker_sees_producten(self) -> None:
        user = _make_user("side_baker2", self.tenant, TenantStaff.ROLE_BAKER)
        self.client.force_login(user)
        resp = self.client.get(reverse("products:list"))
        html = resp.content.decode()
        self.assertIn("Producten", html)

    def test_baker_does_not_see_instellingen(self) -> None:
        user = _make_user("side_baker3", self.tenant, TenantStaff.ROLE_BAKER)
        self.client.force_login(user)
        resp = self.client.get(reverse("products:list"))
        html = resp.content.decode()
        self.assertNotIn("Instellingen", html)

    def test_owner_sees_instellingen(self) -> None:
        user = _make_user("side_owner1", self.tenant, TenantStaff.ROLE_OWNER)
        self.client.force_login(user)
        resp = self.client.get(reverse("core:settings"))
        html = resp.content.decode()
        self.assertIn("Instellingen", html)

    def test_superuser_sees_all(self) -> None:
        su = User.objects.create_superuser(
            username="side_su", password="testpass", email="su@test.nl"
        )
        self.client.force_login(su)
        resp = self.client.get(reverse("core:settings"))
        html = resp.content.decode()
        self.assertIn("Producten", html)
        self.assertIn("Instellingen", html)
        self.assertIn("Bestellingen", html)

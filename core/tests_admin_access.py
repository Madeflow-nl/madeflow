"""
Tests for Django admin access restrictions.

Verifies that only superusers can access /admin/ and /admin/maintenance/.
Staff users (bakkerij-eigenaren) can access backoffice and settings but not admin.
"""

from __future__ import annotations

from django.contrib.auth.models import User
from django.test import TestCase

from core.models import Tenant, TenantStaff


class AdminAccessTests(TestCase):
    """Test that Django admin is restricted to superusers only."""

    tenant: Tenant
    superuser: User
    staff_user: User

    @classmethod
    def setUpTestData(cls) -> None:
        cls.tenant = Tenant.objects.get(pk=1)

        cls.superuser = User.objects.create_superuser(
            username="platform_admin",
            password="testpass123",
        )
        cls.staff_user = User.objects.create_user(
            username="bakkerij_eigenaar",
            password="testpass123",
            is_staff=True,
        )
        TenantStaff.objects.create(
            user=cls.staff_user,
            tenant=cls.tenant,
            role=TenantStaff.ROLE_OWNER,
        )

    def test_superuser_can_access_admin(self) -> None:
        """Superuser gets 200 on /admin/."""
        self.client.login(username="platform_admin", password="testpass123")
        resp = self.client.get("/admin/", follow=True)
        self.assertEqual(resp.status_code, 200)

    def test_staff_without_superuser_denied_admin(self) -> None:
        """Staff-without-superuser is redirected to admin login on /admin/."""
        self.client.login(username="bakkerij_eigenaar", password="testpass123")
        resp = self.client.get("/admin/")
        self.assertEqual(resp.status_code, 302)
        self.assertIn("login", resp.headers.get("Location", ""))

    def test_staff_without_superuser_can_access_settings(self) -> None:
        """Staff-without-superuser can access /settings/ (200)."""
        self.client.login(username="bakkerij_eigenaar", password="testpass123")
        resp = self.client.get("/settings/")
        self.assertEqual(resp.status_code, 200)

    def test_staff_without_superuser_can_access_dashboard(self) -> None:
        """Staff-without-superuser can access /orders/dashboard/ (200)."""
        self.client.login(username="bakkerij_eigenaar", password="testpass123")
        resp = self.client.get("/orders/dashboard/")
        self.assertEqual(resp.status_code, 200)

    def test_anonymous_user_redirected_from_admin(self) -> None:
        """Anonymous user on /admin/ is redirected to login (302)."""
        resp = self.client.get("/admin/")
        self.assertEqual(resp.status_code, 302)

    def test_anonymous_user_redirected_from_settings(self) -> None:
        """Anonymous user on /settings/ is redirected to login (302)."""
        resp = self.client.get("/settings/")
        self.assertEqual(resp.status_code, 302)

    def test_superuser_can_access_maintenance_tools(self) -> None:
        """Superuser gets 200 on /admin/maintenance/."""
        self.client.login(username="platform_admin", password="testpass123")
        resp = self.client.get("/admin/maintenance/")
        self.assertEqual(resp.status_code, 200)

    def test_staff_without_superuser_denied_maintenance_tools(self) -> None:
        """Staff-without-superuser gets 403 on /admin/maintenance/."""
        self.client.login(username="bakkerij_eigenaar", password="testpass123")
        resp = self.client.get("/admin/maintenance/")
        self.assertEqual(resp.status_code, 403)

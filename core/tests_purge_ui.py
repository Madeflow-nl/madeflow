"""
Tests to verify purge UI is not visible outside maintenance pages.
"""

from __future__ import annotations

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse

from core.models import Tenant, TenantStaff


class PurgeUIVisibilityTests(TestCase):
    """Tests that purge UI is not visible on normal pages."""

    def setUp(self) -> None:
        """Set up test data."""
        self.client = Client()
        self.tenant = Tenant.objects.get(pk=1)
        self.staff_user = User.objects.create_user(
            username="staff", password="staff123", is_staff=True
        )
        self.superuser = User.objects.create_superuser(
            username="admin", password="admin123", email="admin@example.com"
        )
        self.regular_user = User.objects.create_user(username="user", password="user123")
        TenantStaff.objects.create(
            user=self.staff_user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER
        )
        TenantStaff.objects.create(
            user=self.superuser, tenant=self.tenant, role=TenantStaff.ROLE_OWNER
        )
        TenantStaff.objects.create(
            user=self.regular_user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER
        )

    def test_dashboard_no_purge_text_staff(self) -> None:
        """Test that dashboard does not contain purge text for staff users."""
        self.client.login(username="staff", password="staff123")
        # core:dashboard now redirects to orders:dashboard
        response = self.client.get(reverse("orders:dashboard"))

        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")

        # Should NOT contain purge-related strings
        self.assertNotIn("purge", content.lower())
        self.assertNotIn("PURGE", content)
        self.assertNotIn("Danger Zone", content)

    def test_dashboard_no_purge_text_superuser(self) -> None:
        """Test that dashboard does not contain purge text for superusers."""
        self.client.login(username="admin", password="admin123")
        # core:dashboard now redirects to orders:dashboard
        response = self.client.get(reverse("orders:dashboard"))

        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")

        # Should NOT contain purge-related strings
        self.assertNotIn("purge", content.lower())
        self.assertNotIn("PURGE", content)
        self.assertNotIn("Danger Zone", content)

    def test_dashboard_no_purge_text_regular_user(self) -> None:
        """Test that dashboard does not contain purge text for regular users."""
        self.client.login(username="user", password="user123")
        # core:dashboard now redirects to orders:dashboard
        response = self.client.get(reverse("orders:dashboard"))

        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")

        # Should NOT contain purge-related strings
        self.assertNotIn("purge", content.lower())
        self.assertNotIn("PURGE", content)
        self.assertNotIn("Danger Zone", content)

    def test_base_template_no_purge_footer(self) -> None:
        """Test that base template does not contain purge footer."""
        self.client.login(username="staff", password="staff123")
        # core:dashboard now redirects to orders:dashboard
        response = self.client.get(reverse("orders:dashboard"))

        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")

        # Should NOT contain purge footer
        self.assertNotIn("purge-debug-footer", content)
        self.assertNotIn("Purge flag", content)

    def test_orders_list_no_purge_text(self) -> None:
        """Test that orders list does not contain purge text."""
        self.client.login(username="staff", password="staff123")
        response = self.client.get(reverse("orders:list"))

        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")

        # Should NOT contain purge-related strings
        self.assertNotIn("purge", content.lower())
        self.assertNotIn("Danger Zone", content)

    def test_maintenance_page_accessible(self) -> None:
        """Test that maintenance page is accessible for admin users."""
        self.client.login(username="admin", password="admin123")
        response = self.client.get(reverse("admin_maintenance_tools"))

        self.assertEqual(response.status_code, 200)

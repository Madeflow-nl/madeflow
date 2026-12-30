"""
Tests for maintenance mode functionality.
"""

from __future__ import annotations

from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.test import Client, TestCase
from django.urls import reverse

from core.models import Tenant
from core.services.maintenance import (
    get_state,
    is_write_locked,
    lock_writes,
    log_maintenance_run,
    unlock_writes,
)


class WriteLockMiddlewareTests(TestCase):
    """Tests for WriteLockMiddleware."""

    def setUp(self) -> None:
        """Set up test data."""
        self.client = Client()
        self.user = User.objects.create_superuser(username="testuser", password="testpass123")
        self.client.login(username="testuser", password="testpass123")
        self.tenant = Tenant.load()

    def test_get_allowed_when_locked(self) -> None:
        """Test that GET requests are allowed even when write lock is active."""
        lock_writes(self.tenant, user=self.user, reason="Test lock")

        # core:dashboard now redirects, use orders:dashboard instead
        response = self.client.get(reverse("orders:dashboard"))
        self.assertEqual(response.status_code, 200)

    def test_post_blocked_when_locked(self) -> None:
        """Test that POST requests are blocked when write lock is active."""
        lock_writes(self.tenant, user=self.user, reason="Test lock")

        # Try to POST to a normal endpoint (simulate order creation)
        response = self.client.post("/orders/", {"test": "data"}, follow=True)

        # Should be redirected with error message (root redirects to /orders/)
        self.assertRedirects(response, "/orders/")
        messages = list(get_messages(response.wsgi_request))
        self.assertTrue(
            any("onderhoud" in str(m) or "read-only" in str(m).lower() for m in messages)
        )

    def test_maintenance_routes_allowed_when_locked(self) -> None:
        """Test that maintenance routes are allowed even when locked."""
        lock_writes(self.tenant, user=self.user, reason="Test lock")

        # Maintenance routes should be accessible
        response = self.client.get("/admin/maintenance/")
        self.assertEqual(response.status_code, 200)

    def test_json_api_blocked_when_locked(self) -> None:
        """Test that JSON API requests return 423 when locked."""
        lock_writes(self.tenant, user=self.user, reason="Test lock")

        response = self.client.post(
            "/orders/api/products/",
            {"test": "data"},
            content_type="application/json",
            HTTP_ACCEPT="application/json",
        )

        self.assertEqual(response.status_code, 423)
        self.assertIn("WRITE_LOCKED", response.json()["code"])

    def test_static_files_allowed_when_locked(self) -> None:
        """Test that static files are allowed even when locked."""
        lock_writes(self.tenant, user=self.user, reason="Test lock")

        # Static files should be accessible (even if they don't exist, we check the middleware doesn't block)
        response = self.client.get("/static/css/main.css")
        # May be 404 if file doesn't exist, but shouldn't be 423
        self.assertNotEqual(response.status_code, 423)


class MaintenanceServiceTests(TestCase):
    """Tests for maintenance service functions."""

    def setUp(self) -> None:
        """Set up test data."""
        self.user = User.objects.create_user(username="testuser", password="testpass123")
        self.tenant = Tenant.load()

    def test_lock_writes(self) -> None:
        """Test locking writes."""
        state = lock_writes(self.tenant, user=self.user, reason="Test lock")

        self.assertTrue(state.write_locked)
        self.assertEqual(state.locked_reason, "Test lock")
        self.assertIsNotNone(state.locked_at)
        self.assertEqual(state.locked_by, self.user)

    def test_unlock_writes(self) -> None:
        """Test unlocking writes."""
        # Lock first
        lock_writes(self.tenant, user=self.user, reason="Test lock")

        # Then unlock
        state = unlock_writes(self.tenant, user=self.user, reason="Test unlock")

        self.assertFalse(state.write_locked)
        self.assertEqual(state.locked_reason, "Test unlock")
        self.assertIsNone(state.locked_at)
        self.assertIsNone(state.locked_by)

    def test_get_state_per_tenant(self) -> None:
        """Test that get_state returns state for the given tenant."""
        state1 = get_state(self.tenant)
        state2 = get_state(self.tenant)

        self.assertEqual(state1.id, state2.id)
        self.assertEqual(state1.tenant_id, self.tenant.pk)

    def test_is_write_locked(self) -> None:
        """Test is_write_locked function."""
        self.assertFalse(is_write_locked(self.tenant))

        lock_writes(self.tenant, user=self.user, reason="Test")
        self.assertTrue(is_write_locked(self.tenant))

        unlock_writes(self.tenant, user=self.user)
        self.assertFalse(is_write_locked(self.tenant))

    def test_log_maintenance_run(self) -> None:
        """Test logging maintenance runs."""
        run = log_maintenance_run(
            action_type="PURGE_DRY_RUN",
            user=self.user,
            success=True,
            params={"test": "param"},
            results={"test": "result"},
        )

        self.assertEqual(run.action_type, "PURGE_DRY_RUN")
        self.assertEqual(run.user, self.user)
        self.assertTrue(run.success)
        self.assertEqual(run.params, {"test": "param"})
        self.assertEqual(run.results, {"test": "result"})

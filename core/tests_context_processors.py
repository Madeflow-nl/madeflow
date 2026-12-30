"""
Tests for context processor API/AJAX guards.

Validates that the guard-dicts (returned for /api/ requests) have exactly
the same keys as the real context processor output (HTML requests).
"""

from __future__ import annotations

from django.contrib.auth.models import User
from django.http import HttpRequest
from django.test import RequestFactory, TestCase

from core.context_processors import (
    brandkit,
    feature_flags,
    maintenance_state,
    sidebar_counts,
    turnstile,
)
from core.models import Tenant


class ContextProcessorGuardKeysTest(TestCase):
    """Guard-dicts must return the same keys as the real context processors."""

    factory: RequestFactory
    tenant: Tenant
    user: User
    staff_user: User

    @classmethod
    def setUpTestData(cls) -> None:
        cls.factory = RequestFactory()
        cls.tenant = Tenant.objects.create(name="Test", slug="test-cp", domain="")
        cls.user = User.objects.create_user(username="cpuser", password="testpass123")
        cls.staff_user = User.objects.create_user(
            username="cpstaff", password="testpass123", is_staff=True
        )

    def _api_request(self) -> HttpRequest:
        request = self.factory.get("/api/products/")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        request.user = self.staff_user
        return request

    def _html_request(self) -> HttpRequest:
        request = self.factory.get("/orders/")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        request.user = self.staff_user
        return request

    def test_feature_flags_guard_keys(self) -> None:
        api_result = feature_flags(self._api_request())
        html_result = feature_flags(self._html_request())
        self.assertEqual(set(api_result.keys()), set(html_result.keys()))

    def test_brandkit_guard_keys(self) -> None:
        api_result = brandkit(self._api_request())
        html_result = brandkit(self._html_request())
        self.assertEqual(set(api_result.keys()), set(html_result.keys()))

    def test_maintenance_state_guard_keys(self) -> None:
        api_result = maintenance_state(self._api_request())
        html_result = maintenance_state(self._html_request())
        self.assertEqual(set(api_result.keys()), set(html_result.keys()))

    def test_sidebar_counts_guard_keys(self) -> None:
        api_result = sidebar_counts(self._api_request())
        html_result = sidebar_counts(self._html_request())
        self.assertEqual(set(api_result.keys()), set(html_result.keys()))

    def test_turnstile_guard_keys(self) -> None:
        api_result = turnstile(self._api_request())
        html_result = turnstile(self._html_request())
        self.assertEqual(set(api_result.keys()), set(html_result.keys()))

    def test_turnstile_exposes_site_key_when_set(self) -> None:
        with self.settings(TURNSTILE_SITE_KEY="0x4AAA-test-site-key"):
            result = turnstile(self._html_request())
        self.assertEqual(result["turnstile_site_key"], "0x4AAA-test-site-key")

    def test_turnstile_empty_when_unset(self) -> None:
        with self.settings(TURNSTILE_SITE_KEY=""):
            result = turnstile(self._html_request())
        self.assertEqual(result["turnstile_site_key"], "")

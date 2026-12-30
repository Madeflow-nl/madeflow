"""Auto-gesplitst uit api/tests.py (3.2.4a tests-package split, 2026-05-03).

Imports zijn breed overgenomen uit het origineel; ruff trimt ongebruikte
tijdens pre-commit.
"""

from __future__ import annotations

from django.test import TestCase
from rest_framework.test import APIClient


class AnalyticsViewNoopTest(TestCase):
    """Test analytics noop endpoint."""

    def test_post_returns_204(self) -> None:
        """POST /api/analytics/view/ returns 204."""
        client = APIClient()
        resp = client.post(
            "/api/analytics/view/",
            {"product_id": 1, "date": "2026-04-01"},
            format="json",
        )
        self.assertEqual(resp.status_code, 204)

    def test_get_not_allowed(self) -> None:
        """GET /api/analytics/view/ returns 405."""
        client = APIClient()
        resp = client.get("/api/analytics/view/")
        self.assertEqual(resp.status_code, 405)

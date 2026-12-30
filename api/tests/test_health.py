"""Auto-gesplitst uit api/tests.py (3.2.4a tests-package split, 2026-05-03).

Imports zijn breed overgenomen uit het origineel; ruff trimt ongebruikte
tijdens pre-commit.
"""

from __future__ import annotations

from django.test import TestCase
from rest_framework.test import APIClient


class HealthEndpointTest(TestCase):
    def setUp(self) -> None:
        self.client = APIClient()

    def test_health_returns_200(self) -> None:
        response = self.client.get("/api/health/")
        self.assertEqual(response.status_code, 200)

    def test_health_returns_ok_status(self) -> None:
        response = self.client.get("/api/health/")
        data = response.json()
        self.assertEqual(data["status"], "ok")
        self.assertIn("version", data)

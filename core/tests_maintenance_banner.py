"""Onderhoudsbanner verschijnt alleen voor platform-operators (superuser).

De banner linkt naar admin-only Maintenance Tools; tenant-rollen (ook een
eigenaar of een is_staff-account dat geen superuser is) horen 'm niet te zien.
"""

from __future__ import annotations

from typing import Any

from django.contrib.auth.models import User
from django.test import RequestFactory

from core.context_processors import maintenance_state
from core.services.maintenance import lock_writes
from core.test_base import MadeFlowTestCase


class MaintenanceBannerVisibilityTests(MadeFlowTestCase):
    """De ``maintenance_state`` context-processor gate't op superuser."""

    def setUp(self) -> None:
        super().setUp()
        lock_writes(self.tenant, reason="deploy")
        self.factory = RequestFactory()

    def _ctx(self, user: User) -> dict[str, Any]:
        req = self.factory.get("/")
        req.tenant = self.tenant  # type: ignore[attr-defined]
        req.user = user
        return maintenance_state(req)

    def test_owner_does_not_see_banner(self) -> None:
        # self.user is owner met is_staff=False.
        self.assertFalse(self._ctx(self.user)["maintenance_write_locked"])

    def test_is_staff_non_superuser_does_not_see_banner(self) -> None:
        staffer = User.objects.create_user(username="staffer", password="pw", is_staff=True)
        self.assertFalse(self._ctx(staffer)["maintenance_write_locked"])

    def test_superuser_sees_banner(self) -> None:
        operator = User.objects.create_superuser(
            username="operator", password="pw", email="op@example.com"
        )
        ctx = self._ctx(operator)
        self.assertTrue(ctx["maintenance_write_locked"])
        self.assertEqual(ctx["maintenance_locked_reason"], "deploy")

"""Tests for the split audit-marker in the order status history.

Verifies that ``OrderSplitService.execute_split`` writes a ``via="split"``
``OrderStatusLog`` marker on the parent (without changing its status), that the
marker is tenant-scoped, and that the timeline renders it as a plain "Gesplitst
in N deelorders"-line instead of a status-transition arrow.

See docs/features/audit-trail-bij-split.md.
"""

from __future__ import annotations

from django.template.loader import render_to_string

from core.models import Tenant
from orders.models import OrderStatusLog, SplitOperationLog
from orders.tests_split_downstream import SplitDownstreamTestBase


class SplitAuditMarkerTests(SplitDownstreamTestBase):
    """The split writes exactly one status-history marker on the parent."""

    def test_split_writes_status_log_marker(self) -> None:
        children = self._do_split()

        logs = OrderStatusLog.objects.filter(order=self.parent, via="split")
        self.assertEqual(logs.count(), 1)

        log = logs.get()
        self.assertEqual(log.actor, self.user)
        self.assertIn(f"Gesplitst in {len(children)} deelorders", log.reason)
        for child in children:
            self.assertIn(f"#{child.order_number}", log.reason)

    def test_split_marker_is_not_a_status_change(self) -> None:
        before = self.parent.status
        self._do_split()
        self.parent.refresh_from_db()

        self.assertEqual(self.parent.status, before)
        log = OrderStatusLog.objects.get(order=self.parent, via="split")
        self.assertEqual(log.old_status, log.new_status)
        self.assertEqual(log.new_status, before)

    def test_split_log_scoped_to_tenant(self) -> None:
        # Tweede tenant zonder eigen split: er mag geen split-log op landen.
        other = Tenant.objects.create(
            name="Andere Bakkerij",
            slug="ander-split-audit",
            domain="ander-split-audit.nl",
            domain_verified=True,
        )
        self._do_split()

        self.assertEqual(
            OrderStatusLog.objects.filter(order__tenant=self.tenant, via="split").count(), 1
        )
        self.assertEqual(OrderStatusLog.objects.filter(order__tenant=other, via="split").count(), 0)

    def test_split_marker_renders_without_status_arrow(self) -> None:
        self._do_split()

        # Render de partial los: de fixture-parent heeft geen echte
        # status-overgangen, dus de split-marker is de enige rij. Daardoor mag
        # het "->"-pijltje niet voorkomen (regressie-vangst tegen "status ->
        # zelfde status").
        html = render_to_string("orders/detail/_status_logs.html", {"order": self.parent})

        self.assertIn("Gesplitst in 2 deelorders", html)
        self.assertNotIn("→", html)
        # Wie het deed staat erbij (actor zonder volledige naam -> username).
        self.assertIn(self.user.username, html)


class SplitslogBadgeRenderTests(SplitDownstreamTestBase):
    """De Splitslogs-kaart kleurt de badge op de echte statuswaarden."""

    def test_completed_split_renders_success_badge(self) -> None:
        self._do_split()
        logs = SplitOperationLog.objects.filter(parent_order=self.parent)

        html = render_to_string(
            "orders/detail/_split_logs.html",
            {"order": self.parent, "split_logs": logs},
        )

        # Een geslaagde split (status COMPLETED) is groen, niet neutraal/grijs.
        self.assertIn("order-detail-log-badge--success", html)
        self.assertNotIn("badge--neutral", html)

    def test_failed_split_renders_error_badge(self) -> None:
        self._do_split()
        log = SplitOperationLog.objects.filter(parent_order=self.parent).get()
        log.status = "FAILED"
        log.save(update_fields=["status"])

        html = render_to_string(
            "orders/detail/_split_logs.html",
            {"order": self.parent, "split_logs": [log]},
        )

        self.assertIn("order-detail-log-badge--error", html)

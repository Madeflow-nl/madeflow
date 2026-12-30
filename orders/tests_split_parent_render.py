"""Render-tests voor split-parent order-detail.

Borgt dat een split-parent geen status-mutaties toont en de juiste
indicatoren rendert. Voortgekomen uit E2E-feedback van COMMIT_9 (issues
#4 en #9). Apart van tests_order_detail_action_bar.py om die file onder
het default 400-line-budget te houden.
"""

from __future__ import annotations

from orders.models import Order
from orders.tests_order_detail_action_bar import ActionBarTestBase


class SplitParentBannerOrderingTests(ActionBarTestBase):
    """#9: child-volgorde in parent-banner matcht child-page lint."""

    def test_split_parent_banner_children_sorted_by_id(self) -> None:
        parent = self._create_order(status="processing")
        parent.is_split_parent = True
        parent.save(update_fields=["is_split_parent"])
        child_first = self._create_order(status="processing")
        child_first.split_parent = parent
        child_first.order_number = "KRS-2026-0099"
        child_first.save(update_fields=["split_parent", "order_number"])
        child_second = self._create_order(status="processing")
        child_second.split_parent = parent
        child_second.order_number = "KRS-2026-0042"
        child_second.save(update_fields=["split_parent", "order_number"])
        html = self._get_html(parent)
        idx_first = html.find(f"#{child_first.order_number}")
        idx_second = html.find(f"#{child_second.order_number}")
        self.assertGreater(idx_first, 0)
        self.assertGreater(idx_second, 0)
        self.assertLess(idx_first, idx_second)


class SplitParentStatusUiTests(ActionBarTestBase):
    """#4: parent toont geen status-mutaties, alleen 'Gesplitst' indicatoren."""

    def _make_parent_and_child(self) -> tuple[Order, Order]:
        parent = self._create_order(status="processing")
        parent.is_split_parent = True
        parent.save(update_fields=["is_split_parent"])
        child = self._create_order(status="processing")
        child.split_parent = parent
        child.save(update_fields=["split_parent"])
        return parent, child

    def test_split_parent_hides_status_track_card(self) -> None:
        parent, child = self._make_parent_and_child()
        parent_html = self._get_html(parent)
        self.assertNotIn("status-track-card", parent_html)
        self.assertNotIn("Andere status", parent_html)
        child_html = self._get_html(child)
        self.assertIn("status-track-card", child_html)

    def test_split_parent_title_shows_gesplitst_pill(self) -> None:
        parent, child = self._make_parent_and_child()
        parent_html = self._get_html(parent)
        self.assertNotIn(">In behandeling</span>", parent_html)
        self.assertIn("split-parent-pill", parent_html)
        self.assertIn(">Gesplitst</span>", parent_html)
        child_html = self._get_html(child)
        self.assertIn(">In behandeling</span>", child_html)

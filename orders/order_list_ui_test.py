"""
Playwright smoke test for Orders page UI layout.

This test verifies that the Orders page renders correctly with all critical controls
after the UI refactor. It does NOT depend on external WooCommerce calls.
"""

from __future__ import annotations

from typing import Any

import pytest
from django.contrib.auth.models import User
from playwright.sync_api import Page, expect


@pytest.fixture(scope="session", autouse=True)
def _ui_test_user(django_db_setup: Any, django_db_blocker: Any) -> None:
    """
    Create the UI test user before Playwright's sync API starts its event loop.
    Otherwise Django ORM calls can raise SynchronousOnlyOperation.
    """

    with django_db_blocker.unblock():
        if not User.objects.filter(username="testuser").exists():
            User.objects.create_user(
                username="testuser",
                password="testpass123",
                is_staff=True,
                is_superuser=True,
            )


@pytest.mark.django_db
class TestOrdersPageUI:
    """Playwright smoke test for Orders page UI."""

    @pytest.fixture(autouse=True)
    def setup_user(self) -> None:
        # User is created once by session-scoped fixture `_ui_test_user`.
        pass

    def test_orders_page_renders_critical_controls(self, page: Page, live_server: Any) -> None:
        """
        Smoke test: Verify Orders page renders with all critical UI controls.

        This test checks DOM presence only - no external API calls.
        """
        # Navigate to login page first
        page.goto(f"{live_server.url}/admin/login/")

        # Login
        page.fill('input[name="username"]', "testuser")
        page.fill('input[name="password"]', "testpass123")
        page.locator(
            'form#login-form input[type="submit"], form#login-form button[type="submit"]'
        ).click()

        # Wait for redirect after login
        page.wait_for_url("**/admin/**", timeout=5000)

        # Navigate to Orders page
        page.goto(f"{live_server.url}/orders/")

        # Wait for page to load
        page.wait_for_load_state("networkidle")

        # Assert Filters card heading
        filters_heading = page.locator('.card-header:has-text("Filters")')
        expect(filters_heading).to_be_visible()

        # Assert filter inputs
        pickup_date_input = page.locator('input[name="pickup_date"]')
        expect(pickup_date_input).to_be_visible()

        from_input = page.locator('input[name="from"]')
        expect(from_input).to_be_visible()

        to_input = page.locator('input[name="to"]')
        expect(to_input).to_be_visible()

        # Assert Pickup Location select
        pickup_location_select = page.locator('select[name="pickup_location"]')
        expect(pickup_location_select).to_be_visible()

        # Assert Status select
        status_select = page.locator('select[name="status"]')
        expect(status_select).to_be_visible()

        # Assert Apply Filters button
        apply_filters_btn = page.locator(
            'button:has-text("Filters toepassen"), button:has-text("Apply Filters")'
        )
        expect(apply_filters_btn).to_be_visible()

        # Assert Clear button
        clear_btn = page.locator('a:has-text("Wissen"), a:has-text("Clear")')
        expect(clear_btn).to_be_visible()

        # Assert "Show all statuses" checkbox
        show_all_checkbox = page.locator('input[name="show_all"][type="checkbox"]')
        expect(show_all_checkbox).to_be_visible()
        show_all_label = page.locator(
            'label.checkbox-label:has(input[name="show_all"][type="checkbox"])'
        )
        expect(show_all_label).to_be_visible()

        # Assert Update Orders button (only visible for staff)
        sync_btn = page.locator("#full-sync-btn")
        expect(sync_btn).to_be_visible()

        # Assert sync status element
        sync_status = page.locator("#sync-status")
        expect(sync_status).to_be_visible()

        # Assert bulk actions: Select Status dropdown
        select_status_dropdown = page.locator("#new-status-select")
        expect(select_status_dropdown).to_be_visible()

        # Assert bulk actions: Update Status button
        update_status_btn = page.locator('#bulk-status-btn:has-text("Update Status")')
        expect(update_status_btn).to_be_visible()

        # Assert bulk actions: Pakbonnen printen button
        pakbonnen_btn = page.locator('#batch-print-btn:has-text("Pakbonnen printen")')
        expect(pakbonnen_btn).to_be_visible()

        # Assert orders table container
        table_container = page.locator(".table-container")
        expect(table_container).to_be_visible()

        # Assert orders table exists
        orders_table = page.locator(".table")
        expect(orders_table).to_be_visible()

        # Assert .orders-page wrapper class is present
        orders_page_wrapper = page.locator(".orders-page")
        expect(orders_page_wrapper).to_be_visible()

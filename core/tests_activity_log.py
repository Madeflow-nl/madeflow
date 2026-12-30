"""Tests for ActivityLog model and activity_log service."""

from __future__ import annotations

from decimal import Decimal

from django.test import RequestFactory

from core.models import ActivityLog
from core.services.activity_log import build_changes, log_activity
from core.test_base import MadeFlowTestCase


class ActivityLogModelTests(MadeFlowTestCase):
    """Tests for the ActivityLog model."""

    def test_create_with_all_fields(self) -> None:
        entry = ActivityLog.objects.create(
            tenant=self.tenant,
            actor=self.user,
            action="settings_updated",
            target_type="tenant",
            target_id=self.tenant.pk,
            target_label="Tab: bedrijf",
            changes={"name": {"old": "Oud", "new": "Nieuw"}},
            ip_address="1.2.3.4",
        )
        self.assertEqual(entry.action, "settings_updated")
        self.assertEqual(entry.target_type, "tenant")
        self.assertEqual(entry.target_id, self.tenant.pk)
        self.assertEqual(entry.target_label, "Tab: bedrijf")
        self.assertEqual(entry.changes, {"name": {"old": "Oud", "new": "Nieuw"}})
        self.assertEqual(entry.ip_address, "1.2.3.4")
        self.assertIsNotNone(entry.created_at)

    def test_create_with_minimal_fields(self) -> None:
        entry = ActivityLog.objects.create(
            tenant=self.tenant,
            actor=None,
            action="system_action",
            target_type="tenant",
        )
        self.assertIsNone(entry.actor)
        self.assertEqual(entry.changes, {})
        self.assertIsNone(entry.target_id)
        self.assertEqual(entry.target_label, "")

    def test_ordering_is_newest_first(self) -> None:
        e1 = ActivityLog.objects.create(
            tenant=self.tenant, actor=self.user, action="first", target_type="tenant"
        )
        e2 = ActivityLog.objects.create(
            tenant=self.tenant, actor=self.user, action="second", target_type="tenant"
        )
        entries = list(ActivityLog.objects.all())
        self.assertEqual(entries[0].pk, e2.pk)
        self.assertEqual(entries[1].pk, e1.pk)

    def test_str_with_actor(self) -> None:
        entry = ActivityLog.objects.create(
            tenant=self.tenant,
            actor=self.user,
            action="customer_edited",
            target_type="customer",
            target_label="Jan de Vries",
        )
        self.assertEqual(str(entry), "testuser: customer_edited customer Jan de Vries")

    def test_str_without_actor(self) -> None:
        entry = ActivityLog.objects.create(
            tenant=self.tenant,
            actor=None,
            action="invoice_created",
            target_type="invoice",
            target_label="MF-2026-0001",
        )
        self.assertEqual(str(entry), "systeem: invoice_created invoice MF-2026-0001")


class LogActivityServiceTests(MadeFlowTestCase):
    """Tests for the log_activity() service function."""

    def test_creates_record_with_correct_fields(self) -> None:
        entry = log_activity(
            tenant=self.tenant,
            actor=self.user,
            action="settings_updated",
            target_type="tenant",
            target_id=self.tenant.pk,
            target_label="Tab: bedrijf",
        )
        self.assertEqual(entry.tenant, self.tenant)
        self.assertEqual(entry.actor, self.user)
        self.assertEqual(entry.action, "settings_updated")
        self.assertEqual(entry.target_type, "tenant")
        self.assertEqual(entry.target_id, self.tenant.pk)
        self.assertIsNone(entry.ip_address)

    def test_extracts_ip_from_cf_connecting_ip(self) -> None:
        factory = RequestFactory()
        request = factory.get("/", HTTP_CF_CONNECTING_IP="203.0.113.42")
        entry = log_activity(
            tenant=self.tenant,
            actor=self.user,
            action="test",
            target_type="test",
            request=request,
        )
        self.assertEqual(entry.ip_address, "203.0.113.42")

    def test_extracts_ip_from_x_forwarded_for(self) -> None:
        factory = RequestFactory()
        request = factory.get("/", HTTP_X_FORWARDED_FOR="198.51.100.1, 10.0.0.1")
        entry = log_activity(
            tenant=self.tenant,
            actor=self.user,
            action="test",
            target_type="test",
            request=request,
        )
        self.assertEqual(entry.ip_address, "198.51.100.1")

    def test_no_request_gives_null_ip(self) -> None:
        entry = log_activity(
            tenant=self.tenant,
            actor=self.user,
            action="test",
            target_type="test",
        )
        self.assertIsNone(entry.ip_address)


class BuildChangesTests(MadeFlowTestCase):
    """Tests for the build_changes() helper function."""

    def test_detects_changed_fields(self) -> None:
        old = {"name": "Jan", "email": "jan@example.com"}
        new = {"name": "Johannes", "email": "jan@example.com"}
        result = build_changes(old, new)
        self.assertIn("name", result)
        self.assertEqual(result["name"]["old"], "Jan")
        self.assertEqual(result["name"]["new"], "Johannes")

    def test_ignores_unchanged_fields(self) -> None:
        old = {"name": "Jan", "email": "jan@example.com"}
        new = {"name": "Jan", "email": "jan@example.com"}
        result = build_changes(old, new)
        self.assertEqual(result, {})

    def test_converts_decimals_to_strings(self) -> None:
        old = {"price": Decimal("9.99")}
        new = {"price": Decimal("12.50")}
        result = build_changes(old, new)
        self.assertEqual(result["price"]["old"], "9.99")
        self.assertEqual(result["price"]["new"], "12.50")


class SettingsActivityLogIntegrationTests(MadeFlowTestCase):
    """Integration tests: settings POST creates ActivityLog entries."""

    def test_settings_post_creates_activity_log(self) -> None:
        response = self.client.post(
            "/settings/bedrijf/",
            {
                "name": self.tenant.name,
                "company_name": "Nieuwe Bakkerij",
                "company_address": "",
                "google_place_id": "",
                "kvk_number": "",
                "btw_number": "",
                "iban": "",
                "notification_email": "",
                "order_prefix": "TST",
            },
        )
        self.assertEqual(response.status_code, 302)
        entry = ActivityLog.objects.filter(tenant=self.tenant, action="settings_updated").first()
        self.assertIsNotNone(entry)
        assert entry is not None
        self.assertEqual(entry.target_label, "Tab: bedrijf")


class CustomerActivityLogIntegrationTests(MadeFlowTestCase):
    """Integration tests: customer edit creates ActivityLog entries."""

    def test_customer_edit_creates_activity_log(self) -> None:
        response = self.client.post(
            f"/customers/{self.customer.pk}/edit/",
            {
                "name": "Nieuwe Naam",
                "email": "",
                "phone": "",
                "note": "",
                "company_name": "",
                "vat_id": "",
                "kvk_number": "",
                "price_category": str(self.price_category.pk),
            },
        )
        self.assertEqual(response.status_code, 302)
        entry = ActivityLog.objects.filter(tenant=self.tenant, action="customer_edited").first()
        self.assertIsNotNone(entry)
        assert entry is not None
        self.assertEqual(entry.target_type, "customer")


class InvoiceActivityLogIntegrationTests(MadeFlowTestCase):
    """Integration tests: invoice mark paid creates ActivityLog entries."""

    def test_invoice_mark_paid_creates_activity_log(self) -> None:
        from orders.models import Invoice

        invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="TEST-2026-0001",
            invoice_date="2026-01-01",
            due_date="2026-01-15",
            total_excl_vat="100.00",
            total_vat="9.00",
            total_incl_vat="109.00",
            line_items=[],
            vat_breakdown=[],
            recipient_snapshot={
                "company": "",
                "person": "Test",
                "email": "",
                "phone": "",
                "address_lines": [],
                "vat_id": "",
                "kvk_number": "",
            },
        )
        response = self.client.post(f"/orders/facturen/api/{invoice.pk}/mark-paid/")
        self.assertEqual(response.status_code, 200)
        entry = ActivityLog.objects.filter(tenant=self.tenant, action="invoice_paid").first()
        self.assertIsNotNone(entry)
        assert entry is not None
        self.assertEqual(entry.target_label, "TEST-2026-0001")

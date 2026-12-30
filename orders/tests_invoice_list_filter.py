"""Tests voor de accounting_sync_status-filter op de facturenlijst-API.

Doorklik vanuit de boekhouding-instellingen: ?accounting_sync_status=failed toont
alleen gefaalde facturen. Een ongeldige waarde wordt genegeerd (geen 500), en de
lijst blijft tenant-gescoped.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal

from core.models import Tenant
from core.test_base import TwoTenantTestCase
from orders.models import Invoice

_URL = "/orders/facturen/api/list/"


def _make_invoice(tenant: Tenant, number: str, status: str) -> Invoice:
    today = date.today()
    return Invoice.objects.create(
        tenant=tenant,
        invoice_number=number,
        invoice_date=today,
        due_date=today + timedelta(days=14),
        total_excl_vat=Decimal("100.00"),
        total_vat=Decimal("9.00"),
        total_incl_vat=Decimal("109.00"),
        accounting_sync_status=status,
    )


class InvoiceListSyncStatusFilterTests(TwoTenantTestCase):
    """De optionele accounting_sync_status-filter."""

    def setUp(self) -> None:
        super().setUp()
        self.failed = _make_invoice(self.tenant, "MF-2026-0001", "failed")
        self.synced = _make_invoice(self.tenant, "MF-2026-0002", "synced")
        self.failed_permanent = _make_invoice(self.tenant, "MF-2026-0003", "failed_permanent")
        self.other_failed = _make_invoice(self.other_tenant, "OT-2026-0001", "failed")

    def _numbers(self, query: str) -> set[str]:
        response = self.client.get(_URL + query)
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        return {item["invoice_number"] for item in data["items"]}

    def test_filter_failed_returns_failed_and_permanent(self) -> None:
        # "failed" = alle gefaalde facturen, incl. failed_permanent (gelijk aan
        # het belletje en de instellingen-teller).
        self.assertEqual(
            self._numbers("?accounting_sync_status=failed"),
            {"MF-2026-0001", "MF-2026-0003"},
        )

    def test_invalid_value_ignored_no_500(self) -> None:
        # Onzin-waarde -> geen filter, geen 500, alle eigen facturen zichtbaar.
        self.assertEqual(
            self._numbers("?accounting_sync_status=DROP"),
            {"MF-2026-0001", "MF-2026-0002", "MF-2026-0003"},
        )

    def test_tenant_isolation(self) -> None:
        # Filter als self.tenant ziet nooit de gefaalde factuur van de andere tenant.
        numbers = self._numbers("?accounting_sync_status=failed")
        self.assertNotIn("OT-2026-0001", numbers)
        self.assertEqual(numbers, {"MF-2026-0001", "MF-2026-0003"})

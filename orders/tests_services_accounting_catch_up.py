"""Inhalen wat op de inrichting wachtte: facturen en dagomzet komen alsnog mee."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from orders.models import Invoice
from orders.services.accounting_catch_up import sync_waiting
from orders.tests_exact_fixtures import invoices_on, with_setup
from orders.tests_exact_setup import SetupBase

_PUSH_INVOICE = "orders.services.providers.exact_invoices.push_invoice"


@invoices_on()
class SyncWaitingTests(SetupBase):
    def _invoice(self, number: str, when: date) -> Invoice:
        return Invoice.objects.create(
            tenant=self.tenant,
            invoice_number=number,
            invoice_date=when,
            due_date=when + timedelta(days=14),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.90"),
            total_incl_vat=Decimal("10.90"),
            accounting_sync_status="pending",
        )

    def test_onvolledige_inrichting_biedt_niets_aan(self) -> None:
        self._invoice("MF-1", date(2027, 1, 4))
        self.assertEqual(sync_waiting(self.tenant), {"offered": 0, "remaining": 0})

    @patch(_PUSH_INVOICE, return_value="entry-1")
    def test_wachtende_factuur_komt_mee(self, inv: MagicMock) -> None:
        # De dagomzet gaat vanaf de boekingenlijst: zie tests_services_accounting_delivery_wiring.
        with_setup(self.config)
        invoice = self._invoice("MF-1", date(2027, 1, 4))
        self.assertEqual(sync_waiting(self.tenant), {"offered": 1, "remaining": 0})
        invoice.refresh_from_db()
        self.assertEqual(invoice.accounting_sync_status, "synced")

    @patch(_PUSH_INVOICE, return_value="entry-1")
    def test_limiet_houdt_de_rest_voor_de_volgende_ronde(self, inv: MagicMock) -> None:
        with_setup(self.config)
        for n in range(3):
            self._invoice(f"MF-{n}", date(2027, 1, 4 + n))
        self.assertEqual(sync_waiting(self.tenant, limit=2), {"offered": 2, "remaining": 1})

    @patch(_PUSH_INVOICE)
    def test_voor_de_startdatum_wordt_buiten_koppeling_en_niet_geboekt(
        self, inv: MagicMock
    ) -> None:
        with_setup(self.config)
        oud = self._invoice("MF-OUD", date(2025, 12, 20))
        sync_waiting(self.tenant)
        inv.assert_not_called()
        oud.refresh_from_db()
        self.assertEqual(oud.accounting_sync_status, "out_of_scope")

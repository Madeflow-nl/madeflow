"""Onvolledig ingericht is niets boeken: de poort in de sync voor pakketten met een inrichtkaart."""

from __future__ import annotations

import copy
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from core.test_base import TwoTenantTestCase
from orders.models import AccountingConfig, Invoice
from orders.services.accounting_sync import sync_invoice
from orders.services.providers import exact_setup
from orders.services.providers.registry import provider_for
from orders.tests_exact_fixtures import SETUP, invoices_on, with_setup
from orders.tests_exact_setup import SetupBase


class FacturenNaarExactTests(SetupBase):
    @patch("orders.services.providers.exact_invoices.push_invoice", return_value="entry-1")
    def test_exact_boekt_facturen_sinds_de_proef_met_de_factuurvorm(self, push: MagicMock) -> None:
        """Proef 30 nov 2026: de schakelaar ``invoices`` staat aan, de factuur gaat naar Exact."""
        with_setup(self.config)
        invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-9",
            invoice_date=date(2027, 1, 4),
            due_date=date(2027, 1, 4) + timedelta(days=14),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.90"),
            total_incl_vat=Decimal("10.90"),
        )
        sync_invoice(invoice)
        push.assert_called_once()
        invoice.refresh_from_db()
        self.assertEqual(invoice.accounting_sync_status, "synced")


@invoices_on()
class OnvolledigIsNietsBoekenTests(SetupBase):
    @patch("orders.services.providers.exact_invoices.push_invoice")
    def test_zonder_inrichting_geen_poging_en_geen_fout_op_de_factuur(
        self, push: MagicMock
    ) -> None:
        invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-1",
            invoice_date=date(2027, 1, 4),
            due_date=date(2027, 1, 4) + timedelta(days=14),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.90"),
            total_incl_vat=Decimal("10.90"),
            accounting_sync_status="pending",
        )
        sync_invoice(invoice)
        push.assert_not_called()
        invoice.refresh_from_db()
        self.assertEqual(invoice.accounting_sync_status, "pending")
        self.assertEqual(invoice.accounting_sync_attempts, 0)
        self.config.refresh_from_db()
        self.assertIn("MadeFlow boekt nog niets in Exact Online", self.config.last_error)

    @patch("orders.services.providers.exact_invoices.push_invoice", return_value="entry-9")
    def test_verstuurde_factuur_wacht_en_komt_na_het_inrichten_alsnog_mee(
        self, push: MagicMock
    ) -> None:
        """Een factuur begint op 'skipped'; zonder wachtstatus zou hij nooit meer meekomen."""
        from orders.services.accounting_catch_up import sync_waiting

        invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-3",
            invoice_date=date(2027, 1, 4),
            due_date=date(2027, 1, 4) + timedelta(days=14),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.90"),
            total_incl_vat=Decimal("10.90"),
        )
        self.assertEqual(invoice.accounting_sync_status, "skipped")
        sync_invoice(invoice)
        invoice.refresh_from_db()
        self.assertEqual(invoice.accounting_sync_status, "pending")
        self.assertEqual(sync_waiting(self.tenant), {"offered": 0, "remaining": 0})
        with_setup(self.config)
        self.assertEqual(sync_waiting(self.tenant), {"offered": 1, "remaining": 0})
        invoice.refresh_from_db()
        self.assertEqual(invoice.accounting_sync_status, "synced")

    @patch("orders.services.providers.exact_daily_revenue.post_list_booking")
    def test_dag_zonder_omzet_is_geen_fout_en_wordt_niet_geboekt(self, push: MagicMock) -> None:
        from orders.models import DailyRevenue
        from orders.services.accounting_sync import sync_daily_revenue

        with_setup(self.config)
        dag = DailyRevenue.objects.create(
            tenant=self.tenant,
            date=date(2027, 1, 6),
            total_excl_vat=Decimal("0.00"),
            total_vat=Decimal("0.00"),
            total_incl_vat=Decimal("0.00"),
            vat_breakdown=[{"rate": "0.0900", "base": "0.00", "amount": "0.00"}],
            payment_breakdown=[{"method": "mollie", "amount": "0.00"}],
        )
        sync_daily_revenue(dag)
        push.assert_not_called()
        dag.refresh_from_db()
        self.assertEqual(dag.accounting_sync_status, "out_of_scope")
        self.assertEqual(dag.accounting_sync_attempts, 0)

    def test_afspraak_meldt_alle_inrichtstappen(self) -> None:
        provider = provider_for(self.config)
        self.assertEqual(len(provider.capabilities.setup_steps), 5)
        self.assertTrue(provider.setup_missing(self.config))

    @patch("orders.services.providers.exact_invoices.push_invoice", return_value="entry-1")
    def test_met_volledige_inrichting_wordt_er_geboekt(self, push: MagicMock) -> None:
        with_setup(self.config)
        invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2",
            invoice_date=date(2027, 1, 4),
            due_date=date(2027, 1, 4) + timedelta(days=14),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.90"),
            total_incl_vat=Decimal("10.90"),
            accounting_sync_status="pending",
        )
        sync_invoice(invoice)
        push.assert_called_once()
        invoice.refresh_from_db()
        self.assertEqual(invoice.accounting_sync_status, "synced")
        self.assertEqual(invoice.accounting_provider, "exact")


class SetupIsolationTests(TwoTenantTestCase):
    def test_rekening_uit_de_lijst_van_een_andere_tenant_wordt_geweigerd(self) -> None:
        eigen = AccountingConfig.objects.create(tenant=self.tenant, provider="exact")
        ander = AccountingConfig.objects.create(tenant=self.other_tenant, provider="exact")
        with_setup(eigen)
        with_setup(ander)
        vreemd = "44444444-aaaa-4bbb-8ccc-000000009999"
        ander.credentials[exact_setup.ACCOUNTS_KEY].append(
            {"id": vreemd, "code": "9999", "name": "Van de ander", "type": 90}
        )
        ander.save(update_fields=["credentials"])
        setup = copy.deepcopy(SETUP)
        setup["payment_accounts"]["pin"] = vreemd
        self.assertEqual(exact_setup.validate_setup(ander, setup), [])
        self.assertIn("rekening voor pin", " ".join(exact_setup.validate_setup(eigen, setup)))

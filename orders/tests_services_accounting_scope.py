"""De regel voor wisselen van pakket: startdatum, pakket per boeking, niets in twee pakketten."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from core.exceptions import AccountingSyncError
from core.models import ActivityLog, Tenant
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import AccountingConfig, DailyRevenue, Invoice
from orders.services.accounting_scope import (
    OUT_OF_SCOPE,
    check_books_from,
    in_other_package,
    in_scope,
    mark_out_of_scope,
    only_this_package,
    set_books_from,
)
from orders.services.accounting_sync import sync_daily_revenue, sync_invoice

_MB_INVOICE = "orders.services.providers.moneybird.push_invoice"
_MB_OPEN = "orders.services.providers.moneybird.ensure_invoice_open"
_SENT_VAT = "orders.services.accounting_sent_vat.record_sent_vat"


def _invoice(tenant: Tenant, number: str, when: date, **extra: Any) -> Invoice:
    fields: dict[str, Any] = {"accounting_sync_status": "pending"} | extra
    return Invoice.objects.create(
        tenant=tenant,
        invoice_number=number,
        invoice_date=when,
        due_date=when + timedelta(days=14),
        total_excl_vat=Decimal("10.00"),
        total_vat=Decimal("0.90"),
        total_incl_vat=Decimal("10.90"),
        **fields,
    )


class ScopeBase(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True
        )


class BooksFromTests(ScopeBase):
    def test_zonder_startdatum_valt_alles_binnen_de_koppeling(self) -> None:
        self.assertTrue(in_scope(self.config, date(2020, 1, 1)))

    def test_voor_de_startdatum_buiten_vanaf_de_startdatum_binnen(self) -> None:
        self.config.books_from = date(2027, 1, 1)
        self.assertFalse(in_scope(self.config, date(2026, 12, 31)))
        self.assertTrue(in_scope(self.config, date(2027, 1, 1)))

    def test_startdatum_moet_de_eerste_van_een_maand_zijn(self) -> None:
        with self.assertRaises(AccountingSyncError):
            set_books_from(self.config, date(2027, 1, 15), actor=self.user)
        self.config.refresh_from_db()
        self.assertIsNone(self.config.books_from)

    def test_startdatum_instellen_wordt_gelogd(self) -> None:
        set_books_from(self.config, date(2027, 1, 1), actor=self.user)
        self.config.refresh_from_db()
        self.assertEqual(self.config.books_from, date(2027, 1, 1))
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="accounting_books_from_set"
            ).exists()
        )


class SyncScopeTests(ScopeBase):
    @patch(_MB_INVOICE)
    def test_factuur_voor_de_startdatum_wordt_niet_geboekt_en_is_geen_fout(
        self, push: MagicMock
    ) -> None:
        self.config.books_from = date(2027, 1, 1)
        self.config.save(update_fields=["books_from"])
        invoice = _invoice(self.tenant, "MF-OUD", date(2026, 12, 28))
        sync_invoice(invoice)
        push.assert_not_called()
        invoice.refresh_from_db()
        self.assertEqual(invoice.accounting_sync_status, OUT_OF_SCOPE)
        self.assertEqual(invoice.accounting_sync_attempts, 0)

    def test_dagomzet_voor_de_startdatum_wordt_niet_geboekt(self) -> None:
        self.config.books_from = date(2027, 1, 1)
        self.config.save(update_fields=["books_from"])
        dag = DailyRevenue.objects.create(
            tenant=self.tenant,
            date=date(2026, 12, 30),
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
        )
        with patch("orders.services.providers.moneybird.push_daily_revenue") as push:
            sync_daily_revenue(dag)
        push.assert_not_called()
        dag.refresh_from_db()
        self.assertEqual(dag.accounting_sync_status, OUT_OF_SCOPE)

    @patch(_SENT_VAT)
    @patch(_MB_OPEN)
    @patch(_MB_INVOICE, return_value="123456")
    def test_boeken_legt_het_pakket_vast(
        self, push: MagicMock, opened: MagicMock, sent: MagicMock
    ) -> None:
        invoice = _invoice(self.tenant, "MF-NIEUW", date(2027, 1, 3))
        sync_invoice(invoice)
        invoice.refresh_from_db()
        self.assertEqual(invoice.accounting_sync_status, "synced")
        self.assertEqual(invoice.accounting_provider, "moneybird")

    @patch(_MB_INVOICE)
    def test_creditnota_op_factuur_in_ander_pakket_wordt_niet_geboekt(
        self, push: MagicMock
    ) -> None:
        origineel = _invoice(
            self.tenant,
            "MF-SNEL",
            date(2026, 12, 5),
            accounting_external_id="oud-id",
            accounting_provider="snelstart",
        )
        credit = _invoice(
            self.tenant, "MF-CREDIT", date(2027, 1, 20), is_credit_note=True, credit_for=origineel
        )
        sync_invoice(credit)
        push.assert_not_called()
        credit.refresh_from_db()
        self.assertEqual(credit.accounting_sync_status, OUT_OF_SCOPE)


class BooksFromChangeTests(ScopeBase):
    def test_startdatum_vervroegen_biedt_opnieuw_aan_wat_nu_binnen_valt(self) -> None:
        self.config.books_from = date(2026, 12, 1)
        self.config.save(update_fields=["books_from"])
        oktober = _invoice(self.tenant, "MF-OKT", date(2026, 10, 15))
        september = _invoice(self.tenant, "MF-SEP", date(2026, 9, 15))
        for inv in (oktober, september):
            mark_out_of_scope(inv)
        set_books_from(self.config, date(2026, 10, 1), actor=self.user)
        oktober.refresh_from_db()
        september.refresh_from_db()
        self.assertEqual(oktober.accounting_sync_status, "pending")
        self.assertEqual(september.accounting_sync_status, OUT_OF_SCOPE)

    def test_startdatum_mag_niet_over_boekingen_van_een_ander_pakket_heen(self) -> None:
        _invoice(
            self.tenant,
            "MF-SNEL",
            date(2026, 11, 20),
            accounting_sync_status="synced",
            accounting_external_id="oud",
            accounting_provider="snelstart",
        )
        with self.assertRaises(AccountingSyncError) as ctx:
            set_books_from(self.config, date(2026, 11, 1), actor=self.user)
        self.assertIn("ander boekhoudpakket", str(ctx.exception))
        set_books_from(self.config, date(2026, 12, 1), actor=self.user)
        self.config.refresh_from_db()
        self.assertEqual(self.config.books_from, date(2026, 12, 1))

    @patch(_MB_INVOICE)
    def test_creditnota_op_factuur_van_voor_de_startdatum_is_buiten_koppeling_geen_fout(
        self, push: MagicMock
    ) -> None:
        self.config.books_from = date(2026, 12, 1)
        self.config.save(update_fields=["books_from"])
        origineel = _invoice(self.tenant, "MF-NOV", date(2026, 11, 25))
        credit = _invoice(
            self.tenant, "CN-0001", date(2026, 12, 3), is_credit_note=True, credit_for=origineel
        )
        sync_invoice(credit)
        push.assert_not_called()
        credit.refresh_from_db()
        self.assertEqual(credit.accounting_sync_status, OUT_OF_SCOPE)
        self.assertEqual(credit.accounting_sync_attempts, 0)

    def test_toets_van_de_startdatum_los_van_het_opslaan(self) -> None:
        check_books_from(self.config, None)
        check_books_from(self.config, date(2027, 1, 1))
        with self.assertRaises(AccountingSyncError):
            check_books_from(self.config, date(2027, 1, 2))
        self.config.refresh_from_db()
        self.assertIsNone(self.config.books_from)

    def test_ontkoppelen_wist_de_startdatum(self) -> None:
        from django.urls import reverse

        self.config.books_from = date(2027, 1, 1)
        self.config.save(update_fields=["books_from"])
        self.client.post(reverse("orders:accounting_disconnect"))
        self.config.refresh_from_db()
        self.assertIsNone(self.config.books_from)


class PackageTests(ScopeBase):
    def test_ander_pakket_wordt_herkend_leeg_telt_niet_als_ander(self) -> None:
        oud = _invoice(self.tenant, "MF-A", date(2026, 12, 1), accounting_provider="snelstart")
        eigen = _invoice(self.tenant, "MF-B", date(2027, 1, 2), accounting_provider="moneybird")
        leeg = _invoice(self.tenant, "MF-C", date(2027, 1, 2))
        self.assertTrue(in_other_package(oud, self.config))
        self.assertFalse(in_other_package(eigen, self.config))
        self.assertFalse(in_other_package(leeg, self.config))
        nummers = set(
            only_this_package(Invoice.objects.filter(tenant=self.tenant), self.config).values_list(
                "invoice_number", flat=True
            )
        )
        self.assertEqual(nummers, {"MF-B", "MF-C"})

    def test_controle_slaat_boekingen_uit_een_ander_pakket_over(self) -> None:
        from orders.services.accounting_drift import _invoice_candidates

        vandaag = date.today()
        _invoice(
            self.tenant,
            "MF-OUD",
            vandaag,
            accounting_sync_status="synced",
            accounting_external_id="111",
            accounting_provider="snelstart",
        )
        _invoice(
            self.tenant,
            "MF-EIGEN",
            vandaag,
            accounting_sync_status="synced",
            accounting_external_id="222",
            accounting_provider="moneybird",
        )
        nummers = [i.invoice_number for i in _invoice_candidates(self.config)]
        self.assertEqual(nummers, ["MF-EIGEN"])

    def test_buiten_koppeling_telt_niet_als_fout(self) -> None:
        from orders.models import FAILED_SYNC_STATUSES

        invoice = _invoice(self.tenant, "MF-X", date(2026, 12, 1))
        mark_out_of_scope(invoice)
        self.assertNotIn(invoice.accounting_sync_status, FAILED_SYNC_STATUSES)
        self.assertNotEqual(invoice.accounting_sync_status, "pending")


class ScopeIsolationTests(TwoTenantTestCase):
    def test_filter_blijft_binnen_de_eigen_tenant(self) -> None:
        config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="exact", is_active=True
        )
        _invoice(self.tenant, "MF-EIGEN", date(2027, 1, 2), accounting_provider="exact")
        _invoice(self.other_tenant, "MF-ANDER", date(2027, 1, 2), accounting_provider="exact")
        eigen = only_this_package(Invoice.objects.filter(tenant=self.tenant), config)
        self.assertEqual([i.invoice_number for i in eigen], ["MF-EIGEN"])

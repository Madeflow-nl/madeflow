"""Rapportmaanden volgen de werktaal; de boekhoud-CSV blijft byte-gelijk (COMMIT_83)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.utils import translation

from core.models import TenantStaff
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Invoice
from orders.services.accounting_csv_export import generate_debtors_csv, generate_journal_csv
from orders.views.reports_export import _fmt_datum


class ReportMonthLanguageTests(FrozenTimeMixin, MadeFlowTestCase):
    def periode(self, language: str) -> str:
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        TenantStaff.objects.filter(tenant=self.tenant, user=self.user).update(
            language_preference=language
        )
        response = self.client.get("/orders/rapportage/export/csv/?period=month&tab=product")
        self.assertEqual(response.status_code, 200)
        regels = response.content.decode("utf-8-sig").splitlines()
        return next(regel for regel in regels if regel.startswith("Periode:"))

    def test_heading_month_follows_the_staff_working_language(self) -> None:
        # Bevroren op woensdag 6 mei 2026; NL is exact de oude vorm.
        self.assertEqual(self.periode("nl"), "Periode: 1 mei 2026 - 31 mei 2026")
        self.assertEqual(self.periode("en"), "Periode: 1 May 2026 - 31 May 2026")
        self.assertEqual(self.periode("de"), "Periode: 1 Mai 2026 - 31 Mai 2026")
        self.assertEqual(self.periode("fr"), "Periode: 1 mai 2026 - 31 mai 2026")

    def test_formatter_is_explicit_and_restores_the_active_language(self) -> None:
        with translation.override("de"):
            self.assertEqual(_fmt_datum(date(2026, 3, 1), "fr"), "1 mars 2026")
            self.assertEqual(translation.get_language(), "de")
        self.assertEqual(_fmt_datum(date(2026, 3, 1), "nl"), "1 maart 2026")
        self.assertEqual(_fmt_datum(date(2026, 3, 1), "en"), "1 March 2026")

    def test_accounting_csv_bytes_do_not_depend_on_the_working_language(self) -> None:
        Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="F-2026-001",
            invoice_date=date(2026, 3, 1),
            due_date=date(2026, 3, 15),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.90"),
            total_incl_vat=Decimal("10.90"),
        )
        invoices = Invoice.objects.for_tenant(self.tenant)
        with translation.override("nl"):
            journal = generate_journal_csv(self.tenant, invoices)
            debtors = generate_debtors_csv(self.tenant, invoices)
        for language in ("en", "de", "fr"):
            with self.subTest(language=language), translation.override(language):
                self.assertEqual(generate_journal_csv(self.tenant, invoices), journal)
                self.assertEqual(generate_debtors_csv(self.tenant, invoices), debtors)
        self.assertIn(b"10.90", journal + debtors)

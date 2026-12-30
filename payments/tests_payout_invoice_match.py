"""Tests voor de pure factuur-match-helper (payout-match, Laag 1).

De helper is puur (geen Mollie, geen request); we maken ``Invoice``-fixtures
direct. ``TwoTenantTestCase`` levert ``tenant``/``other_tenant`` voor de
tenant-isolatie-cases.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from core.test_base import TwoTenantTestCase
from orders.models import Invoice
from payments.payout_invoice_match import match_invoice_payment


class MatchInvoicePaymentTests(TwoTenantTestCase):
    def _invoice(
        self,
        *,
        number: str,
        total: str,
        is_paid: bool = True,
        tenant: Any = None,
    ) -> Invoice:
        return Invoice.objects.create(
            tenant=tenant or self.tenant,
            invoice_number=number,
            invoice_date=date(2026, 6, 1),
            due_date=date(2026, 6, 15),
            total_excl_vat=Decimal(total),
            total_vat=Decimal("0.00"),
            total_incl_vat=Decimal(total),
            is_paid=is_paid,
        )

    def test_betaalde_factuur_met_kloppend_bedrag_matcht(self) -> None:
        invoice = self._invoice(number="KRS-2026-0031", total="138.00")
        result = match_invoice_payment("Factuur KRS-2026-0031", Decimal("138.00"), self.tenant)
        self.assertEqual(result, invoice)

    def test_omschrijving_zonder_factuur_prefix_geen_match(self) -> None:
        self._invoice(number="KRS-2026-0031", total="138.00")
        self.assertIsNone(match_invoice_payment("Bestelling 12345", Decimal("138.00"), self.tenant))

    def test_onbetaalde_factuur_geen_match(self) -> None:
        # Fail-closed: een nog-niet-betaalde factuur telt niet als herkende omzet.
        self._invoice(number="KRS-2026-0040", total="50.00", is_paid=False)
        self.assertIsNone(
            match_invoice_payment("Factuur KRS-2026-0040", Decimal("50.00"), self.tenant)
        )

    def test_onbekend_factuurnummer_geen_match(self) -> None:
        self._invoice(number="KRS-2026-0031", total="138.00")
        self.assertIsNone(
            match_invoice_payment("Factuur KRS-2026-9999", Decimal("138.00"), self.tenant)
        )

    def test_afwijkend_bedrag_geen_match(self) -> None:
        # Kloppend nummer maar het uitbetaalde bedrag wijkt af -> bedrag-guard sluit het uit.
        self._invoice(number="KRS-2026-0031", total="138.00")
        self.assertIsNone(
            match_invoice_payment("Factuur KRS-2026-0031", Decimal("100.00"), self.tenant)
        )

    def test_bedrag_binnen_centtolerantie_matcht(self) -> None:
        invoice = self._invoice(number="KRS-2026-0031", total="138.00")
        result = match_invoice_payment("Factuur KRS-2026-0031", Decimal("138.02"), self.tenant)
        self.assertEqual(result, invoice)

    def test_bedrag_net_buiten_centtolerantie_geen_match(self) -> None:
        self._invoice(number="KRS-2026-0031", total="138.00")
        self.assertIsNone(
            match_invoice_payment("Factuur KRS-2026-0031", Decimal("138.03"), self.tenant)
        )

    def test_factuur_andere_tenant_nooit_gematcht(self) -> None:
        # Tenant B's factuurnummer mag nooit voor tenant A matchen (tenant-isolatie).
        self._invoice(number="KRS-2026-0031", total="138.00", tenant=self.other_tenant)
        self.assertIsNone(
            match_invoice_payment("Factuur KRS-2026-0031", Decimal("138.00"), self.tenant)
        )

    def test_lege_omschrijving_geen_match(self) -> None:
        self._invoice(number="KRS-2026-0031", total="138.00")
        self.assertIsNone(match_invoice_payment("", Decimal("138.00"), self.tenant))

    def test_factuur_prefix_zonder_nummer_geen_match(self) -> None:
        self._invoice(number="KRS-2026-0031", total="138.00")
        self.assertIsNone(match_invoice_payment("Factuur ", Decimal("138.00"), self.tenant))

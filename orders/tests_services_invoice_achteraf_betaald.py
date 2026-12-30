"""Factuur achteraf voor een al betaalde order: direct betaald, geen betaallink.

Aanleiding 12 nov 2026 (KRS-2026-2605): webshop-iDEAL plus pin aan de balie,
achteraf gefactureerd. De factuur kreeg een Mollie-betaallink en de backoffice-
knop "Factuur aanmaken" liet hem open staan, met herinneringen tot gevolg.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.utils import timezone

from orders.services.invoice_service import (
    betalingen_dekken,
    create_invoice_for_order,
    markeer_voldaan_door_betalingen,
)
from orders.tests_invoice_service import InvoiceServiceTestBase
from payments.models import Payment

LINK = "orders.services.invoice_email.create_invoice_payment_link"


class FactuurAchterafBetaaldTest(InvoiceServiceTestBase):
    def _betaal(self, order_id: int, bedrag: str, methode: str) -> None:
        Payment.objects.create(
            order_id=order_id,
            amount=Decimal(bedrag),
            status="paid",
            method=methode,
            paid_at=timezone.now(),
        )

    @patch(LINK)
    def test_webshop_plus_pin_samen_het_totaal_maakt_de_factuur_betaald_zonder_link(
        self, mock_link: MagicMock
    ) -> None:
        order = self._create_order_with_lines(status="completed", total=Decimal("10.90"))
        self._betaal(order.pk, "6.00", "ideal")
        self._betaal(order.pk, "4.90", "pointofsale")

        with self.captureOnCommitCallbacks(execute=True):
            invoice = create_invoice_for_order(order, tenant=self.tenant)

        invoice.refresh_from_db()
        self.assertTrue(invoice.is_paid)
        self.assertIsNotNone(invoice.paid_at)
        mock_link.assert_not_called()

    @patch(LINK)
    def test_gedeeltelijk_betaald_blijft_open_met_betaallink(self, mock_link: MagicMock) -> None:
        order = self._create_order_with_lines(status="completed", total=Decimal("10.90"))
        self._betaal(order.pk, "6.00", "ideal")

        with self.captureOnCommitCallbacks(execute=True):
            invoice = create_invoice_for_order(order, tenant=self.tenant)

        invoice.refresh_from_db()
        self.assertFalse(invoice.is_paid)
        mock_link.assert_called_once()

    @patch(LINK)
    def test_onbetaalde_order_blijft_open(self, mock_link: MagicMock) -> None:
        order = self._create_order_with_lines(status="completed", total=Decimal("10.90"))
        self._betaal(order.pk, "10.90", "ideal")
        Payment.objects.filter(order=order).update(status="failed")

        with self.captureOnCommitCallbacks(execute=True):
            invoice = create_invoice_for_order(order, tenant=self.tenant)

        invoice.refresh_from_db()
        self.assertFalse(invoice.is_paid)


FLAG = "orders.services.accounting_payment_sync.flag_payment_pending"


@patch(LINK)
class BetalingenDekkenEnBoekingTest(InvoiceServiceTestBase):
    def _betaal(self, order_id: int, bedrag: str, methode: str, mollie_id: str | None) -> None:
        Payment.objects.create(
            order_id=order_id,
            amount=Decimal(bedrag),
            status="paid",
            method=methode,
            mollie_payment_id=mollie_id,
            paid_at=timezone.now(),
        )

    def test_betalingen_dekken_telt_alleen_betaalde_payments(self, _link: MagicMock) -> None:
        order = self._create_order_with_lines(status="completed", total=Decimal("10.90"))
        self.assertFalse(betalingen_dekken([order], Decimal("10.90")))
        self._betaal(order.pk, "10.90", "ideal", "tr_a")
        self.assertTrue(betalingen_dekken([order], Decimal("10.90")))
        self.assertFalse(betalingen_dekken([order], Decimal("0")))

    @patch(FLAG)
    def test_mollie_betaald_vlagt_de_boeking(self, mock_flag: MagicMock, _link: MagicMock) -> None:
        order = self._create_order_with_lines(status="completed", total=Decimal("10.90"))
        self._betaal(order.pk, "6.00", "ideal", "tr_web")
        self._betaal(order.pk, "4.90", "pointofsale", "tr_pin")
        invoice = create_invoice_for_order(order, tenant=self.tenant)
        self.assertTrue(invoice.is_paid)
        mock_flag.assert_called_once()

    @patch(FLAG)
    def test_contant_zonder_kenmerk_vlagt_niet_want_de_sync_kan_het_nooit_boeken(
        self, mock_flag: MagicMock, _link: MagicMock
    ) -> None:
        order = self._create_order_with_lines(status="completed", total=Decimal("10.90"))
        self._betaal(order.pk, "10.90", "contant", None)
        invoice = create_invoice_for_order(order, tenant=self.tenant)
        self.assertTrue(invoice.is_paid)
        mock_flag.assert_not_called()

    @patch(FLAG)
    def test_markeer_voldaan_zet_een_open_factuur_op_betaald_zodra_gedekt(
        self, _flag: MagicMock, _link: MagicMock
    ) -> None:
        order = self._create_order_with_lines(status="completed", total=Decimal("10.90"))
        invoice = create_invoice_for_order(order, tenant=self.tenant)
        self.assertFalse(markeer_voldaan_door_betalingen(invoice, [order]))
        self._betaal(order.pk, "10.90", "ideal", "tr_later")
        self.assertTrue(markeer_voldaan_door_betalingen(invoice, [order]))
        invoice.refresh_from_db()
        self.assertTrue(invoice.is_paid)
        self.assertFalse(markeer_voldaan_door_betalingen(invoice, [order]))

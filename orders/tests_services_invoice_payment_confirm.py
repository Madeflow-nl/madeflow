"""Tests voor de gedeelde betaald-bevestig-service (confirm_invoice_paid_from_mollie).

Mockt de Mollie payment-link in de ECHTE vorm: een dict met `paidAt` (zoals `PaymentLink`
van `dict` erft en zijn velden via `_get_property`/`self[name]` leest), nooit een verzonnen
`status`-veld. Een mock met `status` bevestigt een fictie die de echte API niet kent
(Tripwire 2). De paidAt-test is tegelijk de regressie: op de oude `status`-code bleef de
factuur onbetaald.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.utils import timezone
from django.utils.dateparse import parse_datetime

from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig, Invoice
from orders.services.invoice_payment_confirm import (
    confirm_invoice_paid_from_bitcoin,
    confirm_invoice_paid_from_mollie,
)

PAID_AT_ISO = "2026-06-14T10:30:00+00:00"


class ConfirmInvoicePaidFromMollieTests(MadeFlowTestCase):
    """De service zet `open -> betaald` op het echte paidAt-signaal, fail-closed en idempotent."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_tenant_key"
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["mollie_api_key", "accounting_enabled"])
        AccountingConfig.objects.create(tenant=self.tenant, provider="moneybird", is_active=True)
        today = date.today()
        self.invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-0099",
            invoice_date=today,
            due_date=today + timedelta(days=14),
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
            mollie_payment_link_id="pl_confirm_test",
        )

    @patch("mollie.api.client.Client")
    def test_paidat_zet_factuur_op_betaald_met_echte_datum(
        self, mock_client_cls: MagicMock
    ) -> None:
        """Een payment-link met paidAt (en zonder status-veld) zet is_paid + de echte paid_at + pending."""
        mock_client_cls.return_value.payment_links.get.return_value = {"paidAt": PAID_AT_ISO}

        result = confirm_invoice_paid_from_mollie(self.invoice)

        self.assertEqual(result, "paid")
        self.invoice.refresh_from_db()
        self.assertTrue(self.invoice.is_paid)
        self.assertEqual(self.invoice.paid_at, parse_datetime(PAID_AT_ISO))
        self.assertEqual(self.invoice.accounting_payment_status, "pending")

    @patch("mollie.api.client.Client")
    def test_zonder_paidat_blijft_factuur_onbetaald(self, mock_client_cls: MagicMock) -> None:
        """Een payment-link zonder paidAt laat de factuur onbetaald (not_paid)."""
        mock_client_cls.return_value.payment_links.get.return_value = {"paidAt": None}

        result = confirm_invoice_paid_from_mollie(self.invoice)

        self.assertEqual(result, "not_paid")
        self.invoice.refresh_from_db()
        self.assertFalse(self.invoice.is_paid)

    @patch("mollie.api.client.Client")
    def test_al_betaalde_factuur_muteert_niet_en_belt_mollie_niet(
        self, mock_client_cls: MagicMock
    ) -> None:
        """Een al-betaalde factuur is one-way: geen tweede mutatie, geen Mollie-call (idempotent)."""
        self.invoice.is_paid = True
        self.invoice.save(update_fields=["is_paid"])

        result = confirm_invoice_paid_from_mollie(self.invoice)

        self.assertEqual(result, "already_paid")
        mock_client_cls.assert_not_called()

    @patch("mollie.api.client.Client")
    def test_zonder_api_key_blijft_onbetaald(self, mock_client_cls: MagicMock) -> None:
        """Zonder tenant- én settings-key blijft de factuur onbetaald (no_key, geen Mollie-call)."""
        self.tenant.mollie_api_key = ""
        self.tenant.save(update_fields=["mollie_api_key"])

        with self.settings(MOLLIE_API_KEY=""):
            result = confirm_invoice_paid_from_mollie(self.invoice)

        self.assertEqual(result, "no_key")
        self.invoice.refresh_from_db()
        self.assertFalse(self.invoice.is_paid)
        mock_client_cls.assert_not_called()

    @patch("mollie.api.client.Client")
    def test_globale_key_zonder_tenantkey_belt_mollie_niet(
        self, mock_client_cls: MagicMock
    ) -> None:
        """Alleen een globale key: no_key, geen providercall, geen betaald- of boekhoudmutatie."""
        mock_client_cls.return_value.payment_links.get.return_value = {"paidAt": PAID_AT_ISO}
        self.tenant.mollie_api_key = ""
        self.tenant.save(update_fields=["mollie_api_key"])
        status_voor = self.invoice.accounting_payment_status

        with self.settings(MOLLIE_API_KEY="test_platform_only"):
            result = confirm_invoice_paid_from_mollie(self.invoice)

        mock_client_cls.assert_not_called()
        self.assertEqual(result, "no_key")
        self.invoice.refresh_from_db()
        self.assertFalse(self.invoice.is_paid)
        self.assertIsNone(self.invoice.paid_at)
        self.assertEqual(self.invoice.accounting_payment_status, status_voor)

    @patch("mollie.api.client.Client")
    def test_gebruikt_uitsluitend_de_eigen_tenant_key(self, mock_client_cls: MagicMock) -> None:
        """Tenant-isolatie: de Mollie-call gebruikt uitsluitend invoice.tenant.mollie_api_key."""
        mock_client_cls.return_value.payment_links.get.return_value = {"paidAt": PAID_AT_ISO}

        confirm_invoice_paid_from_mollie(self.invoice)

        mock_client_cls.return_value.set_api_key.assert_called_once_with("test_tenant_key")


class ConfirmInvoicePaidFromBitcoinTests(MadeFlowTestCase):
    """De bitcoin-variant: zelfde one-way vastlegging, geen externe call.

    Het geld-signaal is hier al vastgesteld door ``process_btcpay_invoice``
    (server-side herverificatie op de node); deze service legt het alleen vast.
    """

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        AccountingConfig.objects.create(tenant=self.tenant, provider="moneybird", is_active=True)
        today = date.today()
        self.invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-0400",
            invoice_date=today,
            due_date=today + timedelta(days=14),
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
        )

    def test_zet_factuur_op_betaald_en_vlagt_de_boekhouding(self) -> None:
        result = confirm_invoice_paid_from_bitcoin(self.invoice)

        self.assertEqual(result, "paid")
        self.invoice.refresh_from_db()
        self.assertTrue(self.invoice.is_paid)
        self.assertIsNotNone(self.invoice.paid_at)
        self.assertEqual(self.invoice.accounting_payment_status, "pending")

    def test_gebruikt_meegegeven_betaalmoment(self) -> None:
        """De paid_at van de Payment telt, niet het moment van vastleggen."""
        moment = timezone.now() - timedelta(hours=3)

        confirm_invoice_paid_from_bitcoin(self.invoice, paid_at=moment)

        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.paid_at, moment)

    def test_al_betaalde_factuur_muteert_niet_en_logt_luid(self) -> None:
        """Late bitcoin op een al betaalde factuur: niet dubbel boeken, wel melden."""
        eerder = timezone.now() - timedelta(days=1)
        Invoice.objects.filter(pk=self.invoice.pk).update(is_paid=True, paid_at=eerder)
        self.invoice.refresh_from_db()

        with self.assertLogs("orders.services.invoice_payment_confirm", level="ERROR") as logs:
            result = confirm_invoice_paid_from_bitcoin(self.invoice)

        self.assertEqual(result, "already_paid")
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.paid_at, eerder)
        self.assertIn("invoice_paid_after_already_paid", logs.output[0])

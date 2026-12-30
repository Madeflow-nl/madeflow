"""Moneybird-registratie van een met bitcoin betaalde factuur (COMMIT_3).

Bij Mollie lettert Moneybird de betaling af tegen de uitbetaling die op de bank
binnenkomt. Bij bitcoin is er geen bankuitbetaling, dus wordt er direct geboekt
met het BTCPay-invoice-id als kenmerk en (als de bakker die koos) een
tegenrekening, anders blijft de debiteur openstaan.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.utils import timezone

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig, Invoice
from orders.services.accounting_payment_sync import (
    _get_bitcoin_financial_account_id,
    _get_bitcoin_transaction_id,
    sync_invoice_payment,
)
from payments.models import Payment

_PUSH = "orders.services.providers.moneybird.push_payment"


class BitcoinTransactionIdTests(MadeFlowTestCase):
    """Het kenmerk komt uitsluitend van een betaalde bitcoin-betaling op DEZE factuur."""

    def setUp(self) -> None:
        super().setUp()
        self.invoice = _invoice(self.tenant, "MF-2026-0900")

    def test_betaalde_bitcoin_betaling_levert_het_invoice_id(self) -> None:
        Payment.objects.create(
            invoice=self.invoice,
            amount=Decimal("10.90"),
            status="paid",
            method="bitcoin",
            btcpay_invoice_id="BTC-INV-900",
        )

        self.assertEqual(_get_bitcoin_transaction_id(self.invoice), "BTC-INV-900")

    def test_pending_bitcoin_betaling_telt_niet(self) -> None:
        """Alleen echt geld: een openstaande poging is geen betaling."""
        Payment.objects.create(
            invoice=self.invoice,
            amount=Decimal("10.90"),
            status="pending",
            method="bitcoin",
            btcpay_invoice_id="BTC-INV-901",
        )

        self.assertEqual(_get_bitcoin_transaction_id(self.invoice), "")

    def test_betaling_van_andere_factuur_telt_niet(self) -> None:
        """Lookup gaat via invoice.payments, dus tenant en factuur volgen vanzelf."""
        andere = _invoice(self.tenant, "MF-2026-0902")
        Payment.objects.create(
            invoice=andere,
            amount=Decimal("10.90"),
            status="paid",
            method="bitcoin",
            btcpay_invoice_id="BTC-INV-902",
        )

        self.assertEqual(_get_bitcoin_transaction_id(self.invoice), "")

    def test_zonder_betalingen_leeg(self) -> None:
        self.assertEqual(_get_bitcoin_transaction_id(self.invoice), "")


class BitcoinFinancialAccountTests(MadeFlowTestCase):
    """De tegenrekening wordt gecontroleerd tegen de lijst uit de koppeling."""

    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True
        )

    def _set(self, gekozen: str, bekend: list[str]) -> None:
        self.config.credentials = {
            "bitcoin_financial_account_id": gekozen,
            "financial_accounts": [{"id": a, "name": f"Rekening {a}"} for a in bekend],
        }
        self.config.save(update_fields=["credentials"])

    def test_bekende_rekening_wordt_gebruikt(self) -> None:
        self._set("123", ["123", "456"])

        self.assertEqual(_get_bitcoin_financial_account_id(self.config), "123")

    def test_onbekende_rekening_wordt_genegeerd(self) -> None:
        """Opgeheven of handmatig gezet nummer mag nooit een boeking sturen."""
        self._set("999", ["123", "456"])

        self.assertEqual(_get_bitcoin_financial_account_id(self.config), "")

    def test_geen_keuze_is_leeg(self) -> None:
        self._set("", ["123"])

        self.assertEqual(_get_bitcoin_financial_account_id(self.config), "")


class SyncInvoicePaymentBitcoinTests(MadeFlowTestCase):
    """sync_invoice_payment vertakt op betaalwijze."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True
        )
        self.invoice = _invoice(self.tenant, "MF-2026-0910", is_paid=True)
        self.invoice.accounting_external_id = "MB-123"
        self.invoice.accounting_payment_status = "pending"
        self.invoice.save(update_fields=["accounting_external_id", "accounting_payment_status"])

    def _bitcoin_payment(self) -> Payment:
        return Payment.objects.create(
            invoice=self.invoice,
            amount=Decimal("10.90"),
            status="paid",
            method="bitcoin",
            btcpay_invoice_id="BTC-INV-910",
        )

    def _kies_rekening(self, gekozen: str = "555") -> None:
        self.config.credentials = {
            "bitcoin_financial_account_id": gekozen,
            "financial_accounts": [{"id": "555", "name": "Privé"}],
            "ledger_accounts": [{"id": "gb-wallet", "financial_account_id": "555"}],
        }
        self.config.save(update_fields=["credentials"])

    @patch(_PUSH, return_value="pay_1")
    def test_boekt_met_btcpay_kenmerk_en_tegenrekening(self, mock_push: MagicMock) -> None:
        self._bitcoin_payment()
        self._kies_rekening()

        sync_invoice_payment(self.invoice)

        _, kwargs = mock_push.call_args
        self.assertEqual(kwargs["transaction_identifier"], "BTC-INV-910")
        self.assertEqual(kwargs["financial_account_id"], "555")
        # Op het grootboek van de wallet, anders "Te rubriceren" (Lotus, 29-09-2026).
        self.assertEqual(kwargs["ledger_account_id"], "gb-wallet")
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_payment_status, "synced")

    @patch(_PUSH, return_value="pay_2")
    def test_zonder_keuze_alleen_het_kenmerk(self, mock_push: MagicMock) -> None:
        """Debiteur sluit dan niet vanzelf; de boekhouder wijst de rekening toe."""
        self._bitcoin_payment()

        sync_invoice_payment(self.invoice)

        _, kwargs = mock_push.call_args
        self.assertEqual(kwargs["transaction_identifier"], "BTC-INV-910")
        self.assertEqual(kwargs["financial_account_id"], "")

    @patch(_PUSH, return_value="pay_3")
    def test_onbekende_rekening_boekt_zonder_rekening(self, mock_push: MagicMock) -> None:
        self._bitcoin_payment()
        self._kies_rekening("999")

        sync_invoice_payment(self.invoice)

        _, kwargs = mock_push.call_args
        self.assertEqual(kwargs["financial_account_id"], "")

    @patch("orders.services.accounting_payment_sync._get_mollie_transaction_id")
    @patch(_PUSH, return_value="pay_4")
    def test_mollie_pad_blijft_ongewijzigd(
        self, mock_push: MagicMock, mock_mollie: MagicMock
    ) -> None:
        """Regressie: zonder bitcoin-betaling verandert er niets aan het Mollie-pad."""
        mock_mollie.return_value = "tr_abc123"
        self._kies_rekening()

        sync_invoice_payment(self.invoice)

        _, kwargs = mock_push.call_args
        self.assertEqual(kwargs["transaction_identifier"], "tr_abc123")
        self.assertEqual(kwargs["financial_account_id"], "")

    @patch("orders.services.accounting_payment_sync._get_mollie_transaction_id", return_value="")
    @patch(_PUSH)
    def test_geen_enkel_kenmerk_blijft_pending(
        self, mock_push: MagicMock, _mollie: MagicMock
    ) -> None:
        sync_invoice_payment(self.invoice)

        mock_push.assert_not_called()
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_payment_status, "pending")


def _invoice(tenant: Tenant, number: str, *, is_paid: bool = False) -> Invoice:
    vandaag = date.today()
    return Invoice.objects.create(
        tenant=tenant,
        invoice_number=number,
        invoice_date=vandaag,
        due_date=vandaag + timedelta(days=14),
        total_excl_vat=Decimal("10.00"),
        total_vat=Decimal("0.90"),
        total_incl_vat=Decimal("10.90"),
        is_paid=is_paid,
        paid_at=timezone.now() if is_paid else None,
    )

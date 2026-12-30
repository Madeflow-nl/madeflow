"""Tests voor Moneybird push_payment — gemockte API-responses."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from core.exceptions import AccountingSyncError
from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig
from orders.services.providers.moneybird import (
    ensure_invoice_open,
    fetch_financial_accounts,
    push_payment,
)


class PushPaymentTests(MadeFlowTestCase):
    """push_payment registreert een betaling op een bestaande Moneybird-factuur."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={
                "access_token": "test-token",
                "refresh_token": "test-refresh",
                "expires_at": 9999999999,
                "administration_id": "123456",
            },
        )

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_returns_payment_id(self, mock_req: MagicMock) -> None:
        mock_req.return_value = MagicMock(status_code=201, json=lambda: {"id": "pay-123"})
        result = push_payment(
            self.config,
            external_invoice_id="inv-1",
            transaction_identifier="tr_abc",
            price="10.90",
            payment_date="2026-05-26",
        )
        self.assertEqual(result, "pay-123")

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_payload_contains_required_fields(self, mock_req: MagicMock) -> None:
        mock_req.return_value = MagicMock(status_code=201, json=lambda: {"id": "pay-123"})
        push_payment(
            self.config,
            external_invoice_id="inv-1",
            transaction_identifier="tr_abc",
            price="10.90",
            payment_date="2026-05-26",
        )
        # call_args: (method, url, headers, payload)
        method, url, _headers, payload = mock_req.call_args.args
        self.assertEqual(method, "POST")
        self.assertIn("sales_invoices/inv-1/payments.json", url)
        self.assertEqual(payload["payment"]["transaction_identifier"], "tr_abc")
        self.assertEqual(payload["payment"]["price"], "10.90")
        self.assertEqual(payload["payment"]["payment_date"], "2026-05-26")

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_raises_on_non_2xx(self, mock_req: MagicMock) -> None:
        mock_req.return_value = MagicMock(status_code=422, text="Unprocessable")
        with self.assertRaises(AccountingSyncError):
            push_payment(
                self.config,
                external_invoice_id="inv-1",
                transaction_identifier="tr_abc",
                price="10.90",
                payment_date="2026-05-26",
            )


class EnsureInvoiceOpenTests(MadeFlowTestCase):
    """ensure_invoice_open zet een concept-factuur naar open zonder e-mail."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={
                "access_token": "test-token",
                "refresh_token": "test-refresh",
                "expires_at": 9999999999,
                "administration_id": "123456",
            },
        )

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_draft_invoice_gets_sent_manual(self, mock_req: MagicMock) -> None:
        mock_req.side_effect = [
            MagicMock(status_code=200, json=lambda: {"id": "inv-1", "state": "draft"}),
            MagicMock(status_code=200, json=lambda: {"id": "inv-1", "state": "open"}),
        ]
        ensure_invoice_open(self.config, external_invoice_id="inv-1")

        self.assertEqual(mock_req.call_count, 2)
        method, url, _headers, payload = mock_req.call_args.args
        self.assertEqual(method, "PATCH")
        self.assertIn("sales_invoices/inv-1/send_invoice.json", url)
        self.assertEqual(payload["sales_invoice_sending"]["delivery_method"], "Manual")

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_already_open_invoice_is_not_sent_again(self, mock_req: MagicMock) -> None:
        mock_req.return_value = MagicMock(
            status_code=200, json=lambda: {"id": "inv-1", "state": "open"}
        )
        ensure_invoice_open(self.config, external_invoice_id="inv-1")

        # Alleen de GET om de state te checken, geen tweede (send) call.
        self.assertEqual(mock_req.call_count, 1)
        method, url, *_ = mock_req.call_args.args
        self.assertEqual(method, "GET")
        self.assertIn("sales_invoices/inv-1.json", url)

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_raises_when_state_fetch_fails(self, mock_req: MagicMock) -> None:
        mock_req.return_value = MagicMock(status_code=404, text="Not Found")
        with self.assertRaises(AccountingSyncError):
            ensure_invoice_open(self.config, external_invoice_id="inv-1")

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_raises_on_non_2xx_send(self, mock_req: MagicMock) -> None:
        mock_req.side_effect = [
            MagicMock(status_code=200, json=lambda: {"id": "inv-1", "state": "draft"}),
            MagicMock(status_code=422, text="Unprocessable"),
        ]
        with self.assertRaises(AccountingSyncError):
            ensure_invoice_open(self.config, external_invoice_id="inv-1")


class PushPaymentFinancialAccountTests(MadeFlowTestCase):
    """De optionele tegenrekening gaat alleen mee als hij gevuld is."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={
                "access_token": "test-token",
                "refresh_token": "test-refresh",
                "expires_at": 9999999999,
                "administration_id": "123456",
            },
        )

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_rekening_gaat_mee_in_de_payload(self, mock_req: MagicMock) -> None:
        mock_req.return_value = MagicMock(status_code=201, json=lambda: {"id": "pay-1"})

        push_payment(
            self.config,
            external_invoice_id="inv-1",
            transaction_identifier="BTC-INV-1",
            price="10.90",
            payment_date="2026-07-26",
            financial_account_id="555",
        )

        payload = mock_req.call_args[0][3]
        self.assertEqual(payload["payment"]["financial_account_id"], "555")

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_zonder_rekening_geen_veld_in_de_payload(self, mock_req: MagicMock) -> None:
        """Het Mollie-pad stuurt geen lege rekening mee (dat is een ander veld dan 'geen')."""
        mock_req.return_value = MagicMock(status_code=201, json=lambda: {"id": "pay-2"})

        push_payment(
            self.config,
            external_invoice_id="inv-1",
            transaction_identifier="tr_abc",
            price="10.90",
            payment_date="2026-07-26",
        )

        payload = mock_req.call_args[0][3]
        self.assertNotIn("financial_account_id", payload["payment"])


class FetchFinancialAccountsTests(MadeFlowTestCase):
    """De rekeningenlijst wordt genormaliseerd gecachet, zonder save."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={
                "access_token": "test-token",
                "refresh_token": "test-refresh",
                "expires_at": 9999999999,
                "administration_id": "123456",
            },
        )

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_cachet_genormaliseerde_lijst(self, mock_req: MagicMock) -> None:
        mock_req.return_value = MagicMock(
            status_code=200,
            json=lambda: [
                {"id": 555, "name": "Privé", "type": "CashAccount", "identifier": "PRIVE"},
                {"id": 666, "name": "Strike", "type": "BankAccount", "identifier": "STRIKE"},
            ],
        )

        result = fetch_financial_accounts(self.config)

        self.assertEqual(
            result[0],
            {
                "id": "555",
                "name": "Privé",
                "type": "CashAccount",
                "identifier": "PRIVE",
            },
        )
        self.assertEqual(self.config.credentials["financial_accounts"], result)

    @patch("orders.services.providers.moneybird._request_with_retry")
    def test_fout_raised_en_laat_de_cache_ongemoeid(self, mock_req: MagicMock) -> None:
        """Fail-closed: nooit een halve of lege cache na een hapering."""
        self.config.credentials["financial_accounts"] = [{"id": "555", "name": "Privé"}]
        mock_req.return_value = MagicMock(status_code=500, text="boem")

        with self.assertRaises(AccountingSyncError):
            fetch_financial_accounts(self.config)

        self.assertEqual(
            self.config.credentials["financial_accounts"], [{"id": "555", "name": "Privé"}]
        )

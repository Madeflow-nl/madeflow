"""Tests for accounting sync dispatcher with dual gate."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.utils import timezone

from core.exceptions import AccountingSyncError
from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig, AccountingSyncLog, DailyRevenue, Invoice, Order
from orders.services.accounting_sync import (
    get_accounting_config,
    retry_failed_syncs,
    sync_daily_revenue,
    sync_invoice,
)


class GetAccountingConfigTests(MadeFlowTestCase):
    """Test get_accounting_config() dual gate logic."""

    def test_returns_none_if_accounting_disabled(self) -> None:
        self.tenant.accounting_enabled = False
        self.tenant.save(update_fields=["accounting_enabled"])
        self.assertIsNone(get_accounting_config(self.tenant))

    def test_returns_none_if_no_config(self) -> None:
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.assertIsNone(get_accounting_config(self.tenant))

    def test_returns_none_if_config_inactive(self) -> None:
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        AccountingConfig.objects.create(tenant=self.tenant, provider="moneybird", is_active=False)
        self.assertIsNone(get_accounting_config(self.tenant))

    def test_returns_config_when_both_gates_true(self) -> None:
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True
        )
        result = get_accounting_config(self.tenant)
        self.assertEqual(result, config)

    def test_returns_none_enabled_but_inactive(self) -> None:
        """accounting_enabled=True but is_active=False -> None."""
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        AccountingConfig.objects.create(tenant=self.tenant, provider="exact", is_active=False)
        self.assertIsNone(get_accounting_config(self.tenant))


class SyncInvoiceTests(MadeFlowTestCase):
    """Test sync_invoice() dispatcher."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True
        )
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            total_tax=Decimal("0.90"),
        )
        self.invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-0001",
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=14),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.90"),
            total_incl_vat=Decimal("10.90"),
        )
        order.invoice = self.invoice
        order.save(update_fields=["invoice"])

    def test_skips_if_no_config(self) -> None:
        self.tenant.accounting_enabled = False
        self.tenant.save(update_fields=["accounting_enabled"])
        sync_invoice(self.invoice)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_sync_status, "skipped")

    def test_skips_if_already_synced(self) -> None:
        self.invoice.accounting_external_id = "ext-123"
        self.invoice.save(update_fields=["accounting_external_id"])
        sync_invoice(self.invoice)
        # Should not create any log entries
        self.assertEqual(AccountingSyncLog.objects.count(), 0)

    @patch("orders.services.providers.moneybird.ensure_invoice_open")
    @patch("orders.services.providers.moneybird.push_invoice", return_value="mb-456")
    def test_successful_sync(self, mock_push: object, mock_open: MagicMock) -> None:
        sync_invoice(self.invoice)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_sync_status, "synced")
        self.assertEqual(self.invoice.accounting_external_id, "mb-456")
        self.assertEqual(AccountingSyncLog.objects.count(), 1)
        log = AccountingSyncLog.objects.first()
        assert log is not None
        self.assertEqual(log.status, "synced")
        self.assertEqual(log.provider, "moneybird")

    @patch(
        "orders.services.providers.moneybird.push_invoice",
        side_effect=AccountingSyncError("API error"),
    )
    def test_failed_sync(self, mock_push: object) -> None:
        sync_invoice(self.invoice)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_sync_status, "failed")
        self.assertEqual(self.invoice.accounting_sync_attempts, 1)
        log = AccountingSyncLog.objects.first()
        assert log is not None
        self.assertEqual(log.status, "failed")
        self.assertIn("API error", log.error_message)

    @patch(
        "orders.services.providers.moneybird.push_invoice",
        side_effect=AccountingSyncError("API error"),
    )
    def test_sync_logs_on_every_attempt(self, mock_push: object) -> None:
        sync_invoice(self.invoice)
        sync_invoice(self.invoice)
        self.assertEqual(AccountingSyncLog.objects.filter(status="failed").count(), 2)

    @patch("orders.services.providers.snelstart_invoices.push_credit_note", return_value="sn-cn-1")
    def test_snelstart_credit_note_waits(self, mock_push: MagicMock) -> None:
        """SnelStart zonder inrichting: de creditnota wacht, er gaat niets heen."""
        self.config.provider = "snelstart"
        self.config.credentials = {
            "primary_key": "pk",
            "client_key": "ck",
            "bearer_token": "bt",
        }
        self.config.save()

        credit_invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-C001",
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=14),
            total_excl_vat=Decimal("-10.00"),
            total_vat=Decimal("-0.90"),
            total_incl_vat=Decimal("-10.90"),
            is_credit_note=True,
            credit_for=self.invoice,
        )
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("-10.00"),
            total_tax=Decimal("-0.90"),
        )
        order.invoice = credit_invoice
        order.save(update_fields=["invoice"])

        sync_invoice(credit_invoice)
        mock_push.assert_not_called()
        credit_invoice.refresh_from_db()
        self.assertNotEqual(credit_invoice.accounting_sync_status, "synced")
        self.assertEqual(credit_invoice.accounting_external_id, "")

    @patch("orders.services.providers.moneybird.ensure_invoice_open")
    @patch("orders.services.providers.moneybird.push_invoice", return_value="mb-456")
    def test_moneybird_with_toggle_on_books_invoice_open(
        self, mock_push: object, mock_open: MagicMock
    ) -> None:
        """Moneybird + auto_book_invoices aan -> open boeken met de gesyncte external_id."""
        sync_invoice(self.invoice)
        mock_open.assert_called_once()
        called_config, called_ext = mock_open.call_args.args
        self.assertEqual(called_config.pk, self.config.pk)
        self.assertEqual(called_ext, "mb-456")

    @patch("orders.services.providers.moneybird.ensure_invoice_open")
    @patch("orders.services.providers.moneybird.push_invoice", return_value="mb-456")
    def test_toggle_off_does_not_book_open(self, mock_push: object, mock_open: MagicMock) -> None:
        """auto_book_invoices uit -> factuur blijft concept, geen open-boeken-call."""
        self.config.auto_book_invoices = False
        self.config.save(update_fields=["auto_book_invoices"])
        sync_invoice(self.invoice)
        mock_open.assert_not_called()
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_sync_status, "synced")

    @patch("orders.services.providers.moneybird.ensure_invoice_open")
    @patch("orders.services.providers.snelstart_invoices.push_invoice", return_value="sn-1")
    def test_non_moneybird_provider_never_books_open(
        self, mock_push: object, mock_open: MagicMock
    ) -> None:
        """Provider-gate: SnelStart wordt nooit opengeboekt, ook met toggle aan.

        SnelStart zonder inrichting: de factuur wacht.
        """
        self.config.provider = "snelstart"
        self.config.credentials = {"primary_key": "pk", "client_key": "ck", "bearer_token": "bt"}
        self.config.save(update_fields=["provider", "credentials"])
        sync_invoice(self.invoice)
        mock_open.assert_not_called()
        self.invoice.refresh_from_db()
        self.assertNotEqual(self.invoice.accounting_sync_status, "synced")

    @patch(
        "orders.services.providers.moneybird.ensure_invoice_open",
        side_effect=AccountingSyncError("open mislukt"),
    )
    @patch("orders.services.providers.moneybird.push_invoice", return_value="mb-456")
    def test_open_failure_marks_failed_but_keeps_external_id(
        self, mock_push: object, mock_open: object
    ) -> None:
        """Mislukte open-stap -> bestaande vangnet (failed), maar external_id blijft staan
        zodat een retry geen dubbele factuur in Moneybird aanmaakt."""
        sync_invoice(self.invoice)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_sync_status, "failed")
        self.assertEqual(self.invoice.accounting_external_id, "mb-456")
        self.assertEqual(AccountingSyncLog.objects.filter(status="synced").count(), 0)
        self.assertEqual(AccountingSyncLog.objects.filter(status="failed").count(), 1)

    def _make_stuck(self, status: str = "failed") -> None:
        """Zet de factuur in de vastgelopen toestand: aangemaakt maar open-stap faalde."""
        self.invoice.accounting_external_id = "mb-999"
        self.invoice.accounting_sync_status = status
        self.invoice.accounting_sync_attempts = 1
        self.invoice.save(
            update_fields=[
                "accounting_external_id",
                "accounting_sync_status",
                "accounting_sync_attempts",
            ]
        )

    @patch("orders.services.providers.moneybird.ensure_invoice_open")
    @patch("orders.services.providers.moneybird.push_invoice")
    def test_retry_resumes_open_booking_without_repushing(
        self, mock_push: MagicMock, mock_open: MagicMock
    ) -> None:
        """Vastgelopen factuur (external_id gezet, failed) -> retry hervat alleen de
        open-stap en maakt geen dubbele factuur aan in Moneybird."""
        self._make_stuck()
        sync_invoice(self.invoice)
        mock_push.assert_not_called()
        mock_open.assert_called_once_with(self.config, "mb-999")
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_sync_status, "synced")
        self.assertEqual(AccountingSyncLog.objects.filter(status="synced").count(), 1)

    @patch(
        "orders.services.providers.moneybird.ensure_invoice_open",
        side_effect=AccountingSyncError("nog steeds 404"),
    )
    @patch("orders.services.providers.moneybird.push_invoice")
    def test_retry_resume_still_failing_stays_failed_no_repush(
        self, mock_push: MagicMock, mock_open: object
    ) -> None:
        """Blijft de open-stap falen -> factuur blijft failed, pogingen +1, geen push."""
        self._make_stuck()
        sync_invoice(self.invoice)
        mock_push.assert_not_called()
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_sync_status, "failed")
        self.assertEqual(self.invoice.accounting_sync_attempts, 2)

    @patch("orders.services.providers.moneybird.ensure_invoice_open")
    @patch("orders.services.providers.moneybird.push_invoice")
    def test_synced_invoice_with_external_id_not_resumed(
        self, mock_push: MagicMock, mock_open: MagicMock
    ) -> None:
        """Al volledig synced (external_id + status synced) -> niets doen."""
        self._make_stuck(status="synced")
        sync_invoice(self.invoice)
        mock_push.assert_not_called()
        mock_open.assert_not_called()

    @patch("orders.services.providers.moneybird.ensure_invoice_open")
    @patch("orders.services.providers.moneybird.push_invoice")
    def test_toggle_off_stuck_invoice_not_resumed(
        self, mock_push: MagicMock, mock_open: MagicMock
    ) -> None:
        """auto_book_invoices uit -> een failed+external_id factuur wordt niet
        alsnog open geboekt op retry (open-boeken laat de bakker dan aan zichzelf)."""
        self.config.auto_book_invoices = False
        self.config.save(update_fields=["auto_book_invoices"])
        self._make_stuck()
        sync_invoice(self.invoice)
        mock_open.assert_not_called()
        mock_push.assert_not_called()

    @patch("orders.services.providers.moneybird.ensure_invoice_open")
    @patch("orders.services.providers.moneybird.push_credit_note", return_value="mb-cn-1")
    def test_moneybird_credit_note_also_books_open(
        self, mock_push: object, mock_open: MagicMock
    ) -> None:
        """Ook een creditnota wordt opengeboekt (afletterbaar voor bank-terugbetaling)."""
        credit_invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-C001",
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=14),
            total_excl_vat=Decimal("-10.00"),
            total_vat=Decimal("-0.90"),
            total_incl_vat=Decimal("-10.90"),
            is_credit_note=True,
            credit_for=self.invoice,
        )
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("-10.00"),
            total_tax=Decimal("-0.90"),
        )
        order.invoice = credit_invoice
        order.save(update_fields=["invoice"])
        sync_invoice(credit_invoice)
        mock_open.assert_called_once()
        _config, called_ext = mock_open.call_args.args
        self.assertEqual(called_ext, "mb-cn-1")


class RetryFailedSyncsTests(MadeFlowTestCase):
    """Test retry_failed_syncs()."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True
        )

    def _create_invoice(self, *, sync_status: str = "failed") -> Invoice:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            total_tax=Decimal("0.90"),
        )
        invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number=f"MF-{Invoice.objects.count() + 1}",
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=14),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.90"),
            total_incl_vat=Decimal("10.90"),
            accounting_sync_status=sync_status,
        )
        order.invoice = invoice
        order.save(update_fields=["invoice"])
        return invoice

    def test_skips_if_accounting_disabled(self) -> None:
        self.tenant.accounting_enabled = False
        self.tenant.save(update_fields=["accounting_enabled"])
        self._create_invoice()
        stats = retry_failed_syncs(self.tenant)
        self.assertEqual(stats["retried"], 0)

    @patch("orders.services.providers.moneybird.ensure_invoice_open")
    @patch("orders.services.providers.moneybird.push_invoice", return_value="mb-789")
    def test_retries_failed_invoices(self, mock_push: object, mock_open: MagicMock) -> None:
        self._create_invoice(sync_status="failed")
        stats = retry_failed_syncs(self.tenant)
        self.assertEqual(stats["retried"], 1)
        self.assertEqual(stats["succeeded"], 1)

    def test_does_not_retry_failed_permanent(self) -> None:
        self._create_invoice(sync_status="failed_permanent")
        stats = retry_failed_syncs(self.tenant)
        self.assertEqual(stats["retried"], 0)

    def test_does_not_retry_skipped(self) -> None:
        self._create_invoice(sync_status="skipped")
        stats = retry_failed_syncs(self.tenant)
        self.assertEqual(stats["retried"], 0)


class SyncDailyRevenueLedgerValidationTests(MadeFlowTestCase):
    """Test _validate_ledger_mapping() in sync_daily_revenue()."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])

    def _create_daily_revenue(self) -> DailyRevenue:
        # Vaste datum vóór de cutover (1 okt 2026): deze klasse test de mapping-check op
        # het memoriaal-pad. Met date.today() liep hij vanaf de cutover via de externe
        # factuur en faalde test_passes_with_mapping_present.
        return DailyRevenue.objects.create(
            tenant=self.tenant,
            date=date(2026, 9, 30),
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
        )

    def test_fails_with_empty_mapping_moneybird(self) -> None:
        """sync_daily_revenue raises AccountingSyncError als mapping leeg is."""
        AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={"access_token": "t", "ledger_accounts_mapping": {}},
        )
        dr = self._create_daily_revenue()
        sync_daily_revenue(dr)
        dr.refresh_from_db()
        self.assertEqual(dr.accounting_sync_status, "failed")
        log = AccountingSyncLog.objects.filter(daily_revenue=dr).first()
        assert log is not None
        self.assertIn("Grootboekrekening-mapping ontbreekt", log.error_message)

    def test_exact_zonder_inrichting_wacht_en_faalt_niet(self) -> None:
        """Exact heeft een inrichtkaart: onvolledig is niets boeken, het record blijft wachten."""
        from orders.models import AccountingDelivery

        AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="exact",
            is_active=True,
            credentials={},
            list_from=date(2026, 9, 1),
        )
        dr = self._create_daily_revenue()
        dr.ledger_vat_breakdown = [
            {"ledger_category": "8001", "rate": "0.0900", "base": "100.00", "amount": "9.00"}
        ]
        dr.payment_breakdown = [{"method": "mollie", "amount": "109.00"}]
        dr.save(update_fields=["ledger_vat_breakdown", "payment_breakdown"])
        sync_daily_revenue(dr)
        dr.refresh_from_db()
        self.assertEqual(dr.accounting_sync_status, "pending")
        self.assertEqual(dr.accounting_sync_attempts, 0)
        # De deur begint geen poging zolang de inrichting niet af is.
        self.assertFalse(AccountingDelivery.objects.filter(tenant=self.tenant).exists())

    def test_snelstart_needs_no_ledger_mapping(self) -> None:
        """SnelStart boekt vanaf de boekingenlijst met de inrichtkaart; geen rubriek-mapping."""
        AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="snelstart",
            is_active=True,
            credentials={"client_key": "ck", "ledger_accounts_mapping": {}},
        )
        dr = self._create_daily_revenue()
        sync_daily_revenue(dr)
        dr.refresh_from_db()
        self.assertNotEqual(dr.accounting_sync_status, "failed")
        self.assertFalse(
            AccountingSyncLog.objects.filter(
                daily_revenue=dr, error_message__contains="Grootboekrekening-mapping"
            ).exists()
        )

    @patch("orders.services.providers.moneybird.push_daily_revenue", return_value="mb-dr-1")
    def test_passes_with_mapping_present(self, mock_push: object) -> None:
        """sync_daily_revenue werkt als mapping aanwezig is."""
        AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={
                "access_token": "t",
                "expires_at": 9999999999,
                "ledger_accounts_mapping": {"8001": "abc123"},
            },
        )
        dr = self._create_daily_revenue()
        sync_daily_revenue(dr)
        dr.refresh_from_db()
        self.assertEqual(dr.accounting_sync_status, "synced")

    def test_sync_invoice_not_blocked_by_empty_mapping(self) -> None:
        """sync_invoice wordt NIET beperkt door ledger mapping check."""
        AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={"access_token": "t", "ledger_accounts_mapping": {}},
        )
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            total_tax=Decimal("0.90"),
        )
        invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-LEDGER-001",
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=14),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.90"),
            total_incl_vat=Decimal("10.90"),
        )
        order.invoice = invoice
        order.save(update_fields=["invoice"])
        with (
            patch("orders.services.providers.moneybird.push_invoice", return_value="mb-inv-1"),
            patch("orders.services.providers.moneybird.ensure_invoice_open"),
        ):
            sync_invoice(invoice)
        invoice.refresh_from_db()
        self.assertEqual(invoice.accounting_sync_status, "synced")

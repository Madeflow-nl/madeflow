"""Tests voor het payment-registratie-statusspoor op Invoice (los van de factuur-sync)."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

import requests
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from alerts.models import Alert
from alerts.services import AlertService
from branding.models import BrandKit
from core.exceptions import AccountingSyncError
from core.test_base import MadeFlowTestCase
from orders.models import (
    AccountingConfig,
    AccountingSyncLog,
    Invoice,
    Order,
    OrderLine,
    PickupLocation,
)
from orders.services.accounting_payment_sync import (
    _get_mollie_transaction_id,
    flag_payment_pending,
    sync_invoice_payment,
)
from orders.services.order_status import OrderStatusService
from payments.models import Payment
from products.models import Product, ProductPrice


class InvoicePaymentStatusTests(MadeFlowTestCase):
    """De accounting_payment_* velden en de mark_payment_* methodes op Invoice."""

    def setUp(self) -> None:
        super().setUp()
        self.invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-0001",
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=14),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.90"),
            total_incl_vat=Decimal("10.90"),
        )

    def test_default_status_is_skipped(self) -> None:
        """Een verse factuur staat fail-closed op skipped (er gebeurt niets tot expliciet gezet)."""
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_payment_status, "skipped")
        self.assertIsNone(self.invoice.accounting_payment_synced_at)
        self.assertEqual(self.invoice.accounting_payment_external_id, "")
        self.assertEqual(self.invoice.accounting_payment_attempts, 0)

    def test_mark_payment_pending(self) -> None:
        self.invoice.mark_payment_pending()
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_payment_status, "pending")

    def test_mark_payment_synced(self) -> None:
        self.invoice.mark_payment_synced("pay-123")
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_payment_status, "synced")
        self.assertEqual(self.invoice.accounting_payment_external_id, "pay-123")
        self.assertIsNotNone(self.invoice.accounting_payment_synced_at)

    def test_mark_payment_failed_increments_attempts(self) -> None:
        self.invoice.mark_payment_failed()
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_payment_status, "failed")
        self.assertEqual(self.invoice.accounting_payment_attempts, 1)

    def test_mark_payment_failed_permanent_after_five(self) -> None:
        """Na 5 pogingen wordt de status failed_permanent (spiegel van mark_sync_failed)."""
        for _ in range(5):
            self.invoice.mark_payment_failed()
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_payment_status, "failed_permanent")
        self.assertEqual(self.invoice.accounting_payment_attempts, 5)

    def test_mark_payment_methods_do_not_touch_invoice_sync_track(self) -> None:
        """Kruisbesmetting: de payment-methodes raken is_paid en accounting_sync_status niet."""
        is_paid_before = self.invoice.is_paid
        sync_status_before = self.invoice.accounting_sync_status

        self.invoice.mark_payment_pending()
        self.invoice.mark_payment_synced("pay-123")
        self.invoice.mark_payment_failed()
        self.invoice.refresh_from_db()

        self.assertEqual(self.invoice.is_paid, is_paid_before)
        self.assertEqual(self.invoice.accounting_sync_status, sync_status_before)


class SyncInvoicePaymentTests(MadeFlowTestCase):
    """_get_mollie_transaction_id en sync_invoice_payment: gating, idempotentie, fail-closed."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True
        )
        self.invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-0001",
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=14),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.90"),
            total_incl_vat=Decimal("10.90"),
            is_paid=True,
            paid_at=timezone.now(),
            accounting_external_id="mb-inv-1",
            accounting_payment_status="pending",
        )

    def _link_paid_order(self, mollie_payment_id: str = "tr_caseB") -> None:
        """Koppel een betaalde order aan de factuur (geval B)."""
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.90"),
            total_tax=Decimal("0.90"),
            invoice=self.invoice,
        )
        Payment.objects.create(
            order=order, amount=Decimal("10.90"), status="paid", mollie_payment_id=mollie_payment_id
        )

    def _add_direct_debit_payment(self, mollie_payment_id: str = "tr_caseC") -> None:
        """Een automatische afschrijving hangt aan de FACTUUR, niet aan een order."""
        Payment.objects.create(
            invoice=self.invoice,
            amount=Decimal("10.90"),
            status="paid",
            paid_at=timezone.now(),
            mollie_payment_id=mollie_payment_id,
        )

    def test_incasso_betaling_levert_het_kenmerk(self) -> None:
        """Geval C: de betaling hangt aan de factuur en er is geen betaallink.

        Zonder deze tak bleef een afgeschreven factuur eeuwig op pending staan:
        het geld binnen, de boekhouding open, en geen enkele melding.
        """
        self._add_direct_debit_payment()

        self.assertEqual(_get_mollie_transaction_id(self.invoice), "tr_caseC")

    def test_order_betaling_wint_van_de_incasso_betaling(self) -> None:
        """Geval B blijft voorgaan; het bestaande pad verandert niet."""
        self._link_paid_order()
        self._add_direct_debit_payment()

        self.assertEqual(_get_mollie_transaction_id(self.invoice), "tr_caseB")

    def test_openstaande_incasso_levert_geen_kenmerk(self) -> None:
        """Alleen een betaalde afschrijving telt; fail-closed op de rest."""
        Payment.objects.create(
            invoice=self.invoice,
            amount=Decimal("10.90"),
            status="pending",
            mollie_payment_id="tr_open",
        )

        self.assertEqual(_get_mollie_transaction_id(self.invoice), "")

    # --- _get_mollie_transaction_id ---

    def test_get_tr_id_case_b_linked_paid_order(self) -> None:
        self._link_paid_order("tr_caseB")
        self.assertEqual(_get_mollie_transaction_id(self.invoice), "tr_caseB")

    @patch("mollie.api.client.Client")
    def test_get_tr_id_case_a_payment_link(self, mock_client_cls: MagicMock) -> None:
        self.invoice.mollie_payment_link_id = "plink_1"
        self.invoice.save(update_fields=["mollie_payment_link_id"])
        self.tenant.mollie_api_key = "test_live_key"
        self.tenant.save(update_fields=["mollie_api_key"])

        client = mock_client_cls.return_value
        resp = MagicMock()
        resp.json.return_value = {"_embedded": {"payments": [{"id": "tr_caseA", "status": "paid"}]}}
        client.perform_http_call.return_value = resp

        self.assertEqual(_get_mollie_transaction_id(self.invoice), "tr_caseA")

    def test_get_tr_id_returns_empty_when_nothing(self) -> None:
        """Geen order en geen betaallink -> "" (fail-closed)."""
        self.assertEqual(_get_mollie_transaction_id(self.invoice), "")

    # --- sync_invoice_payment gating ---

    @patch("orders.services.providers.moneybird.push_payment")
    def test_skips_non_moneybird_provider(self, mock_push: MagicMock) -> None:
        self.config.provider = "exact"
        self.config.save(update_fields=["provider"])
        self.invoice.accounting_payment_status = "skipped"
        self.invoice.save(update_fields=["accounting_payment_status"])

        sync_invoice_payment(self.invoice)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_payment_status, "skipped")
        mock_push.assert_not_called()

    @patch("orders.services.providers.moneybird.push_payment")
    def test_stays_pending_without_external_id(self, mock_push: MagicMock) -> None:
        self.invoice.accounting_external_id = ""
        self.invoice.save(update_fields=["accounting_external_id"])

        sync_invoice_payment(self.invoice)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_payment_status, "pending")
        mock_push.assert_not_called()

    @patch("orders.services.providers.moneybird.push_payment")
    def test_idempotent_skip_when_already_synced(self, mock_push: MagicMock) -> None:
        self._link_paid_order()
        self.invoice.accounting_payment_status = "synced"
        self.invoice.save(update_fields=["accounting_payment_status"])

        sync_invoice_payment(self.invoice)
        mock_push.assert_not_called()

    @patch("orders.services.providers.moneybird.push_payment")
    def test_fail_closed_no_transaction_id(self, mock_push: MagicMock) -> None:
        """Betaald + gesynct maar geen tr_... -> blijft pending, geen call."""
        sync_invoice_payment(self.invoice)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_payment_status, "pending")
        mock_push.assert_not_called()

    @patch("orders.services.providers.moneybird.push_payment")
    def test_success_marks_synced_and_logs(self, mock_push: MagicMock) -> None:
        self._link_paid_order("tr_ok")
        mock_push.return_value = "pay-1"

        sync_invoice_payment(self.invoice)
        self.invoice.refresh_from_db()

        mock_push.assert_called_once()
        _args, kwargs = mock_push.call_args
        self.assertEqual(kwargs["transaction_identifier"], "tr_ok")
        self.assertEqual(kwargs["external_invoice_id"], "mb-inv-1")
        self.assertEqual(kwargs["price"], "10.90")
        self.assertEqual(self.invoice.accounting_payment_status, "synced")
        self.assertEqual(self.invoice.accounting_payment_external_id, "pay-1")
        self.assertTrue(
            AccountingSyncLog.objects.filter(invoice=self.invoice, status="synced").exists()
        )

    @patch("orders.services.providers.moneybird.push_payment")
    def test_mollie_payment_lands_on_the_intermediate_ledger(self, mock_push: MagicMock) -> None:
        """Zonder rekening parkeerde Moneybird hem op "Te rubriceren" (prod, mei-sep 2026)."""
        self.config.credentials = {"ledger_accounts_mapping": {"1300": "ledger-tussen"}}
        self.config.save(update_fields=["credentials"])
        self._link_paid_order("tr_ok")
        mock_push.return_value = "pay-1"

        sync_invoice_payment(self.invoice)

        _args, kwargs = mock_push.call_args
        self.assertEqual(kwargs["ledger_account_id"], "ledger-tussen")
        self.assertEqual(kwargs["financial_account_id"], "")

    @patch("orders.services.providers.moneybird.push_payment")
    def test_mollie_payment_without_mapping_keeps_old_route(self, mock_push: MagicMock) -> None:
        self._link_paid_order("tr_ok")
        mock_push.return_value = "pay-1"

        sync_invoice_payment(self.invoice)

        _args, kwargs = mock_push.call_args
        self.assertEqual(kwargs["ledger_account_id"], "")

    @patch("orders.services.providers.moneybird.push_payment")
    def test_provider_error_marks_failed(self, mock_push: MagicMock) -> None:
        self._link_paid_order("tr_err")
        mock_push.side_effect = AccountingSyncError("Moneybird 422")

        sync_invoice_payment(self.invoice)
        self.invoice.refresh_from_db()

        self.assertEqual(self.invoice.accounting_payment_status, "failed")
        self.assertEqual(self.invoice.accounting_payment_attempts, 1)
        self.assertTrue(
            AccountingSyncLog.objects.filter(invoice=self.invoice, status="failed").exists()
        )

    @patch("orders.services.providers.moneybird.push_payment")
    def test_provider_error_now_creates_alert(self, mock_push: MagicMock) -> None:
        # COMMIT_1 (besluit 1): de AccountingSyncError-arm zet nu direct het belletje,
        # symmetrisch met het factuurpad (was: pas bij de nachtcron).
        self._link_paid_order("tr_err2")
        mock_push.side_effect = AccountingSyncError("Moneybird 422")

        sync_invoice_payment(self.invoice)

        self.assertEqual(
            Alert.objects.filter(
                tenant=self.tenant, alert_type="accounting_payment_failed", is_read=False
            ).count(),
            1,
        )

    @patch("orders.services.providers.moneybird.push_payment")
    def test_timeout_marks_failed_and_creates_alert(self, mock_push: MagicMock) -> None:
        # Netwerk-timeout viel voorheen stil in de bare except (status bleef pending).
        self._link_paid_order("tr_timeout")
        mock_push.side_effect = requests.Timeout("read timed out")

        sync_invoice_payment(self.invoice)
        self.invoice.refresh_from_db()

        self.assertEqual(self.invoice.accounting_payment_status, "failed")
        self.assertEqual(self.invoice.accounting_payment_attempts, 1)
        self.assertTrue(
            AccountingSyncLog.objects.filter(invoice=self.invoice, status="failed").exists()
        )
        self.assertEqual(
            Alert.objects.filter(
                tenant=self.tenant, alert_type="accounting_payment_failed", is_read=False
            ).count(),
            1,
        )

    @patch("orders.services.providers.moneybird.push_payment")
    def test_double_call_registers_once(self, mock_push: MagicMock) -> None:
        self._link_paid_order("tr_once")
        mock_push.return_value = "pay-1"

        sync_invoice_payment(self.invoice)
        self.invoice.refresh_from_db()
        sync_invoice_payment(self.invoice)

        mock_push.assert_called_once()


class FlagPaymentPendingTests(MadeFlowTestCase):
    """flag_payment_pending: pending bij een pakket dat betalingen registreert (Moneybird, Exact)."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-0001",
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=14),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.90"),
            total_incl_vat=Decimal("10.90"),
            is_paid=True,
        )

    def test_moneybird_sets_pending(self) -> None:
        AccountingConfig.objects.create(tenant=self.tenant, provider="moneybird", is_active=True)
        flag_payment_pending(self.invoice)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_payment_status, "pending")

    def test_exact_sets_pending(self) -> None:
        """Sinds COMMIT_12b boekt Exact ontvangsten per factuur."""
        AccountingConfig.objects.create(tenant=self.tenant, provider="exact", is_active=True)
        flag_payment_pending(self.invoice)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_payment_status, "pending")

    def test_snelstart_payments_become_pending(self) -> None:
        """SnelStart boekt ontvangsten sinds 30 nov 2026 (PLAN_SNELSTART_ONTVANGSTEN)."""
        AccountingConfig.objects.create(tenant=self.tenant, provider="snelstart", is_active=True)
        flag_payment_pending(self.invoice)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_payment_status, "pending")

    def test_no_config_stays_skipped(self) -> None:
        flag_payment_pending(self.invoice)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_payment_status, "skipped")


class PaymentAlertTests(MadeFlowTestCase):
    """AlertService.create_or_update_payment_alert: failed + failed_permanent zichtbaar."""

    def _make_invoice(self, number: str, payment_status: str) -> Invoice:
        return Invoice.objects.create(
            tenant=self.tenant,
            invoice_number=number,
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=14),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.90"),
            total_incl_vat=Decimal("10.90"),
            accounting_payment_status=payment_status,
        )

    def test_creates_alert_for_failed_and_permanent(self) -> None:
        self._make_invoice("MF-2026-0001", "failed")
        self._make_invoice("MF-2026-0002", "failed_permanent")
        self._make_invoice("MF-2026-0003", "synced")  # telt niet mee

        AlertService.create_or_update_payment_alert(self.tenant)

        alert = Alert.objects.get(tenant=self.tenant, alert_type="accounting_payment_failed")
        self.assertIn("2", alert.title)

    def test_dismisses_when_no_failures(self) -> None:
        Alert.objects.create(
            tenant=self.tenant,
            alert_type="accounting_payment_failed",
            title="oud",
            message="oud",
        )
        AlertService.create_or_update_payment_alert(self.tenant)
        self.assertFalse(
            Alert.objects.filter(
                tenant=self.tenant, alert_type="accounting_payment_failed", is_read=False
            ).exists()
        )


class WebhookPaymentWiringTests(MadeFlowTestCase):
    """Geval A: de webhook zet pending zonder externe registratie-call (besluit B)."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.mollie_api_key = "test_live_key"
        self.tenant.save(update_fields=["accounting_enabled", "mollie_api_key"])
        AccountingConfig.objects.create(tenant=self.tenant, provider="moneybird", is_active=True)
        self.invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-0001",
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=14),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.90"),
            total_incl_vat=Decimal("10.90"),
            mollie_payment_link_id="plink_webhook",
        )

    @patch("mollie.api.client.Client")
    def test_webhook_sets_pending_without_external_call(self, mock_client_cls: MagicMock) -> None:
        mock_client_cls.return_value.payment_links.get.return_value = {
            "paidAt": "2026-06-14T10:30:00+00:00"
        }

        resp = self.client.post(reverse("api:payments-invoice-webhook"), {"id": "plink_webhook"})
        self.assertEqual(resp.status_code, 200)

        self.invoice.refresh_from_db()
        self.assertTrue(self.invoice.is_paid)
        self.assertEqual(self.invoice.accounting_payment_status, "pending")
        # Geen registratie naar Moneybird in de webhook (besluit B).
        self.assertFalse(AccountingSyncLog.objects.filter(invoice=self.invoice).exists())
        self.assertEqual(self.invoice.accounting_payment_external_id, "")

    @patch("orders.services.providers.moneybird.push_payment")
    @patch("mollie.api.client.Client")
    def test_webhook_makes_no_registration_call(
        self, mock_client_cls: MagicMock, mock_push: MagicMock
    ) -> None:
        """Het webhook-pad doet GEEN registratie-call naar Moneybird (besluit B)."""
        mock_client_cls.return_value.payment_links.get.return_value = {
            "paidAt": "2026-06-14T10:30:00+00:00"
        }
        url = reverse("api:payments-invoice-webhook")

        # Vast querybudget: de wiring voegt alleen een config-lookup + de pending-save toe,
        # geen registratie-call naar Moneybird. Stijgt dit, dan sluipt er een externe call in.
        # 10 sinds de automatische incasso (PLAN_HERHALING_INCASSO): de webhook kijkt eerst
        # één keer of dit een incasso-betaling is (Payment met factuur-doel) voor hij het
        # betaallink-pad loopt.
        # Sessiecookies: twee voorheen luie authqueries en drie vaste generatiechecks (+5).
        # Profieltaal (meertaligheid COMMIT_21, 34bf2a682): de testclient is ingelogd als
        # medewerker, dus de taalmiddleware leest diens voorkeur (+1). Mollie zelf post anoniem.
        with self.assertNumQueries(16):
            self.client.post(url, {"id": "plink_webhook"})

        mock_push.assert_not_called()

    @patch("mollie.api.client.Client")
    def test_double_webhook_flags_once(self, mock_client_cls: MagicMock) -> None:
        mock_client_cls.return_value.payment_links.get.return_value = {
            "paidAt": "2026-06-14T10:30:00+00:00"
        }
        url = reverse("api:payments-invoice-webhook")

        self.client.post(url, {"id": "plink_webhook"})
        self.client.post(url, {"id": "plink_webhook"})  # tweede webhook: idempotent

        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_payment_status, "pending")


class SyncAccountingPaymentsCommandTests(MadeFlowTestCase):
    """Het achtergrond-command zet pending betalingen door, idempotent en gegate."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        AccountingConfig.objects.create(tenant=self.tenant, provider="moneybird", is_active=True)
        self.invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-0001",
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=14),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.90"),
            total_incl_vat=Decimal("10.90"),
            is_paid=True,
            paid_at=timezone.now(),
            accounting_external_id="mb-inv-1",
            accounting_payment_status="pending",
        )

    def _link_paid_order(self, tr: str = "tr_cmd") -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.90"),
            total_tax=Decimal("0.90"),
            invoice=self.invoice,
        )
        Payment.objects.create(
            order=order, amount=Decimal("10.90"), status="paid", mollie_payment_id=tr
        )

    @patch("orders.services.providers.moneybird.push_payment")
    def test_command_syncs_pending(self, mock_push: MagicMock) -> None:
        self._link_paid_order("tr_cmd")
        mock_push.return_value = "pay-1"

        call_command("sync_accounting_payments")

        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_payment_status, "synced")
        mock_push.assert_called_once()

    @patch("orders.services.providers.moneybird.push_payment")
    def test_command_skips_without_external_id_until_filled(self, mock_push: MagicMock) -> None:
        """Volgorde: factuur nog niet gesynct -> command laat op pending; daarna wel."""
        self._link_paid_order("tr_cmd")
        mock_push.return_value = "pay-1"
        self.invoice.accounting_external_id = ""
        self.invoice.save(update_fields=["accounting_external_id"])

        call_command("sync_accounting_payments")
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_payment_status, "pending")
        mock_push.assert_not_called()

        # Factuur-sync vult external_id -> volgende run registreert.
        self.invoice.accounting_external_id = "mb-inv-1"
        self.invoice.save(update_fields=["accounting_external_id"])
        call_command("sync_accounting_payments")
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_payment_status, "synced")
        mock_push.assert_called_once()

    @patch("orders.services.providers.moneybird.push_payment")
    def test_command_idempotent_double_run(self, mock_push: MagicMock) -> None:
        self._link_paid_order("tr_cmd")
        mock_push.return_value = "pay-1"

        call_command("sync_accounting_payments")
        call_command("sync_accounting_payments")

        mock_push.assert_called_once()

    @patch("orders.services.providers.moneybird.push_payment")
    def test_command_skips_disabled_tenant(self, mock_push: MagicMock) -> None:
        self._link_paid_order("tr_cmd")
        self.tenant.accounting_enabled = False
        self.tenant.save(update_fields=["accounting_enabled"])

        call_command("sync_accounting_payments")
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_payment_status, "pending")
        mock_push.assert_not_called()

    @patch("orders.services.providers.moneybird.push_payment")
    def test_retry_picks_up_failed_payment(self, mock_push: MagicMock) -> None:
        """retry_failed_syncs registreert ook gefaalde betalingen opnieuw."""
        from orders.services.accounting_sync import retry_failed_syncs

        self._link_paid_order("tr_cmd")
        self.invoice.accounting_payment_status = "failed"
        self.invoice.save(update_fields=["accounting_payment_status"])
        mock_push.return_value = "pay-1"

        retry_failed_syncs(self.tenant)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_payment_status, "synced")


class GevalBAutoInvoiceWiringTests(MadeFlowTestCase):
    """Geval B: een betaalde webshop-order -> auto-factuur is_paid + pending; command -> synced."""

    def setUp(self) -> None:
        super().setUp()
        self.service = OrderStatusService()
        self.tenant.accounting_enabled = True
        self.tenant.kvk_number = "12345678"
        self.tenant.btw_number = "NL123456789B01"
        self.tenant.iban = "NL91ABNA0417164300"
        self.tenant.invoice_prefix = "TST"
        self.tenant.save()
        AccountingConfig.objects.create(tenant=self.tenant, provider="moneybird", is_active=True)

        brandkit = BrandKit.load(self.tenant)
        brandkit.invoice_payment_terms_days = 14
        brandkit.save()

        self.price_category.allowed_payment_methods = ["mollie", "cod"]
        self.price_category.is_default = True
        self.price_category.save()

        self.location = PickupLocation.objects.create(
            name="Winkel", type="shop", is_active=True, tenant=self.tenant
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR-PAY-001",
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("5.00")
        )

    def _create_paid_order(self) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            wants_invoice=True,
            billing_name="Test Klant",
            billing_email="test@example.com",
            billing_address_1="Teststraat 1",
            billing_postcode="1234 AB",
            billing_city="Teststad",
            pickup_date=date.today(),
            pickup_location=self.location,
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            tax_rate=Decimal("0.0900"),
        )
        Payment.objects.create(
            order=order,
            amount=order.total,
            status="paid",
            mollie_payment_id=f"tr_b_{order.pk}",
            paid_at=timezone.now(),
        )
        return order

    @patch("orders.services.invoice_email.send_invoice_email", return_value=True)
    def test_auto_invoice_sets_pending(self, mock_send: MagicMock) -> None:
        order = self._create_paid_order()
        self.service.transition(order, "processing", via="webhook")

        order.refresh_from_db()
        assert order.invoice is not None
        self.assertTrue(order.invoice.is_paid)
        self.assertEqual(order.invoice.accounting_payment_status, "pending")

    @patch("orders.services.providers.moneybird.push_payment")
    @patch("orders.services.invoice_email.send_invoice_email", return_value=True)
    def test_command_registers_after_factuur_synced(
        self, mock_send: MagicMock, mock_push: MagicMock
    ) -> None:
        order = self._create_paid_order()
        self.service.transition(order, "processing", via="webhook")
        order.refresh_from_db()
        invoice = order.invoice
        assert invoice is not None

        # Factuur-sync vult external_id (los spoor) -> command kan registreren.
        invoice.accounting_external_id = "mb-inv-b"
        invoice.save(update_fields=["accounting_external_id"])
        mock_push.return_value = "pay-b"

        call_command("sync_accounting_payments")
        invoice.refresh_from_db()
        self.assertEqual(invoice.accounting_payment_status, "synced")
        mock_push.assert_called_once()

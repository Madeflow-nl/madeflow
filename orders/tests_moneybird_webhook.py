"""Tests voor het inkomende Moneybird paid-webhook-endpoint + Celery-taak.

View-laag: status-matrix (happy, 400, 401, no-op).
Task-laag: idempotent factuur-update, tenant-isolatie, onbekende factuur = no-op.
Integratie: dubbele POST -> factuur 1x op paid via DB-level dedupe.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.http import HttpResponse
from django.test import Client, override_settings
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig, Invoice, Order
from orders.tasks import process_moneybird_paid_webhook

# Pad uit MONEYBIRD_PAID_WEBHOOK_PATH; webhook hangt op de landing-host.
WEBHOOK_PATH = "/webhooks/moneybird/invoice-paid/"


def _post_landing(client: Client, body: dict[str, str]) -> HttpResponse:
    """POST naar de landing-host (madeflow.nl), simuleert cross-domain."""
    resp = client.post(
        WEBHOOK_PATH,
        data=json.dumps(body),
        content_type="application/json",
        HTTP_HOST="madeflow.nl",
    )
    return resp  # type: ignore[return-value]


def _valid_payload(
    *,
    admin: str = "admin-1",
    webhook_token: str = "the-token",  # noqa: S107  test-fixture, geen echt secret
    entity_id: str = "mb-inv-1",
) -> dict[str, str]:
    return {
        "administration_id": admin,
        "webhook_token": webhook_token,
        "entity_id": entity_id,
        "entity_type": "SalesInvoice",
        "action": "sales_invoice_state_changed_to_paid",
    }


@override_settings(ALLOWED_HOSTS=["*"], MADEFLOW_DOMAIN="madeflow.nl")
class MoneybirdWebhookViewTests(MadeFlowTestCase):
    """View status-matrix: happy, 400, 401, no-op."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={
                "access_token": "test-at",
                "expires_at": 9999999999,
                "administration_id": "admin-1",
            },
            webhook_token="the-token",
        )
        self.anon = Client()

    @patch("orders.views.moneybird_webhook.process_moneybird_paid_webhook.delay")
    def test_happy_path_returns_200_and_queues_task(self, mock_delay: MagicMock) -> None:
        resp = _post_landing(self.anon, _valid_payload())
        self.assertEqual(resp.status_code, 200)
        mock_delay.assert_called_once_with(self.config.tenant_id, "mb-inv-1")

    @patch("orders.views.moneybird_webhook.process_moneybird_paid_webhook.delay")
    def test_invalid_json_body_returns_200_no_task(self, mock_delay: MagicMock) -> None:
        """Pre-flight POST van Moneybird komt hier doorgaans (lege/onverwachte body);
        moet 200 geven of webhook-registratie faalt. Geen taak gequeued."""
        resp = self.anon.post(
            WEBHOOK_PATH,
            data="not-json{",
            content_type="application/json",
            HTTP_HOST="madeflow.nl",
        )
        self.assertEqual(resp.status_code, 200)
        mock_delay.assert_not_called()

    @patch("orders.views.moneybird_webhook.process_moneybird_paid_webhook.delay")
    def test_missing_form_field_returns_200_no_task(self, mock_delay: MagicMock) -> None:
        """Form-invalid (bv. pre-flight POST zonder onze velden): 200 + geen taak."""
        body = _valid_payload()
        del body["entity_id"]
        resp = _post_landing(self.anon, body)
        self.assertEqual(resp.status_code, 200)
        mock_delay.assert_not_called()

    @patch("orders.views.moneybird_webhook.process_moneybird_paid_webhook.delay")
    def test_unknown_administration_returns_200_no_task(self, mock_delay: MagicMock) -> None:
        """Losgekoppelde administratie: 200 zodat Moneybird niet retryt, geen state-change."""
        resp = _post_landing(self.anon, _valid_payload(admin="unknown-999"))
        self.assertEqual(resp.status_code, 200)
        mock_delay.assert_not_called()

    @patch("orders.views.moneybird_webhook.process_moneybird_paid_webhook.delay")
    def test_token_mismatch_returns_401(self, mock_delay: MagicMock) -> None:
        """Bekende administratie maar verkeerd token: fail-closed 401, geen taak."""
        resp = _post_landing(self.anon, _valid_payload(webhook_token="wrong-token"))
        self.assertEqual(resp.status_code, 401)
        mock_delay.assert_not_called()

    @patch("orders.views.moneybird_webhook.process_moneybird_paid_webhook.delay")
    def test_wrong_action_returns_200_no_task(self, mock_delay: MagicMock) -> None:
        """Event waar we ons niet voor hebben aangemeld: 200 + no-op."""
        body = _valid_payload()
        body["action"] = "sales_invoice_state_changed_to_open"
        resp = _post_landing(self.anon, body)
        self.assertEqual(resp.status_code, 200)
        mock_delay.assert_not_called()

    @patch("orders.views.moneybird_webhook.process_moneybird_paid_webhook.delay")
    def test_empty_webhook_token_on_config_rejects(self, mock_delay: MagicMock) -> None:
        """Config zonder geregistreerd token: elk inkomend token faalt fail-closed."""
        self.config.webhook_token = ""
        self.config.save(update_fields=["webhook_token"])
        resp = _post_landing(self.anon, _valid_payload(webhook_token="any-token"))
        self.assertEqual(resp.status_code, 401)
        mock_delay.assert_not_called()


@override_settings(
    ALLOWED_HOSTS=["*"],
    MADEFLOW_DOMAIN="madeflow.nl",
    CELERY_TASK_ALWAYS_EAGER=True,
    CELERY_TASK_EAGER_PROPAGATES=True,
)
class MoneybirdWebhookTenantIsolationTests(MadeFlowTestCase):
    """Tenant-isolatie: token van tenant A mag geen factuur van tenant B raken."""

    def setUp(self) -> None:
        super().setUp()
        from core.models import Tenant

        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config_a = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={
                "access_token": "at-a",
                "expires_at": 9999999999,
                "administration_id": "admin-A",
            },
            webhook_token="token-A",
        )

        # Tweede tenant met eigen Moneybird-config én eigen factuur.
        self.tenant_b = Tenant.objects.create(
            name="Tenant B", slug="tenant-b", accounting_enabled=True
        )
        self.config_b = AccountingConfig.objects.create(
            tenant=self.tenant_b,
            provider="moneybird",
            is_active=True,
            credentials={
                "access_token": "at-b",
                "expires_at": 9999999999,
                "administration_id": "admin-B",
            },
            webhook_token="token-B",
        )
        self.invoice_b = Invoice.objects.create(
            tenant=self.tenant_b,
            invoice_number="MF-B-001",
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=14),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.90"),
            total_incl_vat=Decimal("10.90"),
            accounting_external_id="mb-inv-from-b",
        )
        self.anon = Client()

    def test_token_a_cannot_pay_invoice_of_tenant_b(self) -> None:
        """Token+admin van A met entity_id van B: admin-lookup resolveert naar A,
        taak zoekt binnen tenant A en vindt factuur niet -> geen state-change op B."""
        # Echte taak (geen mock) zodat we de tenant-scoping verifieren.
        body = _valid_payload(admin="admin-A", webhook_token="token-A", entity_id="mb-inv-from-b")
        resp = _post_landing(self.anon, body)
        self.assertEqual(resp.status_code, 200)

        self.invoice_b.refresh_from_db()
        self.assertFalse(self.invoice_b.is_paid)


class ProcessMoneybirdPaidWebhookTaskTests(MadeFlowTestCase):
    """Celery-taak: idempotente factuur-update binnen tenant-scope."""

    def setUp(self) -> None:
        super().setUp()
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
            invoice_number="MF-2026-W001",
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=14),
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.90"),
            total_incl_vat=Decimal("10.90"),
            accounting_external_id="mb-inv-X",
        )
        order.invoice = self.invoice
        order.save(update_fields=["invoice"])

    def test_marks_invoice_paid(self) -> None:
        process_moneybird_paid_webhook(self.tenant.pk, "mb-inv-X")
        self.invoice.refresh_from_db()
        self.assertTrue(self.invoice.is_paid)
        self.assertIsNotNone(self.invoice.paid_at)

    def test_idempotent_already_paid_noop(self) -> None:
        self.invoice.is_paid = True
        self.invoice.paid_at = timezone.now()
        self.invoice.save(update_fields=["is_paid", "paid_at"])
        original_paid_at = self.invoice.paid_at

        process_moneybird_paid_webhook(self.tenant.pk, "mb-inv-X")

        self.invoice.refresh_from_db()
        # paid_at niet overschreven -> de tweede call heeft niks gedaan.
        self.assertEqual(self.invoice.paid_at, original_paid_at)

    def test_unknown_external_id_is_noop(self) -> None:
        """Onbekende factuur: log + no-op (geen exception, geen retry-loop)."""
        process_moneybird_paid_webhook(self.tenant.pk, "mb-inv-DOES-NOT-EXIST")
        self.invoice.refresh_from_db()
        self.assertFalse(self.invoice.is_paid)

    def test_duplicate_calls_pay_once(self) -> None:
        """Twee opeenvolgende calls voor zelfde factuur: 1x op paid (DB-dedupe)."""
        process_moneybird_paid_webhook(self.tenant.pk, "mb-inv-X")
        self.invoice.refresh_from_db()
        first_paid_at = self.invoice.paid_at
        self.assertTrue(self.invoice.is_paid)

        # Tweede call: idempotency-check (is_paid) triggert no-op.
        process_moneybird_paid_webhook(self.tenant.pk, "mb-inv-X")
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.paid_at, first_paid_at)

    def test_creditfactuur_betaald_in_moneybird_is_terugbetaald(self) -> None:
        """Besluit 5 okt: Moneybird betaald op een creditfactuur = geld terug."""
        credit = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="CN-2026-W001",
            invoice_date=date.today(),
            due_date=date.today(),
            is_credit_note=True,
            credit_for=self.invoice,
            total_excl_vat=Decimal("-10.00"),
            total_vat=Decimal("-0.90"),
            total_incl_vat=Decimal("-10.90"),
            accounting_external_id="mb-cn-X",
        )
        self.assertEqual(credit.status, "refund_open")
        process_moneybird_paid_webhook(self.tenant.pk, "mb-cn-X")
        credit.refresh_from_db()
        self.assertIsNotNone(credit.refunded_at)
        self.assertEqual(credit.status, "refunded")

    def test_gewone_factuur_krijgt_geen_refunded_at(self) -> None:
        process_moneybird_paid_webhook(self.tenant.pk, "mb-inv-X")
        self.invoice.refresh_from_db()
        self.assertIsNone(self.invoice.refunded_at)

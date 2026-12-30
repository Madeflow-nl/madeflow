"""Status van credit-refunds bijwerken: factuur-webhook en dagelijks vangnet."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.test import override_settings
from django.utils import timezone

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from orders.models import Invoice
from orders.services.credit_refund_sync import (
    failed_credit_refunds,
    refresh_credit_refund,
    reverify_open_credit_refunds,
    sync_credit_refunds_for_webhook,
)
from orders.services.credit_refund_text import credit_refund_mail_context, mail_credit_note
from payments.models import Payment, Refund


def _mollie_client(refund_id: str, status: str) -> MagicMock:
    client = MagicMock()
    mollie_payment = MagicMock()
    mollie_refund = MagicMock(spec=["id", "status"])
    mollie_refund.id = refund_id
    mollie_refund.status = status
    mollie_payment.refunds.list.return_value = [mollie_refund]
    client.payments.get.return_value = mollie_payment
    return client


class CreditRefundSyncBase(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        for tenant, key in ((self.tenant, "key_a"), (self.other_tenant, "key_b")):
            tenant.is_demo = False
            tenant.mollie_api_key = key
            tenant.save(update_fields=["is_demo", "mollie_api_key"])
        self.original = self._invoice(self.tenant, "KRS-2026-0112")
        self.credit = self._invoice(
            self.tenant,
            "CN-2026-0003",
            is_credit_note=True,
            credit_for=self.original,
            total_incl_vat=Decimal("-4.50"),
            is_paid=False,
        )
        self.payment = Payment.objects.create(
            invoice=self.original,
            amount=Decimal("22.00"),
            status="paid",
            mollie_payment_id="tr_link_sync",
            paid_at=timezone.now(),
        )
        self.refund = Refund.objects.create(
            payment=self.payment,
            amount=Decimal("4.50"),
            credit_note=self.credit,
            status=Refund.STATUS_PENDING,
            mollie_refund_id="re_sync",
        )

    def _invoice(self, tenant: Any, number: str, **kwargs: Any) -> Invoice:
        defaults: dict[str, Any] = {
            "invoice_number": number,
            "tenant": tenant,
            "invoice_date": date(2026, 10, 1),
            "due_date": date(2026, 10, 15),
            "total_excl_vat": Decimal("20.18"),
            "total_vat": Decimal("1.82"),
            "total_incl_vat": Decimal("22.00"),
            "is_paid": True,
        }
        defaults.update(kwargs)
        return Invoice.objects.create(**defaults)


class CreditRefundSyncTest(CreditRefundSyncBase):
    def test_webhook_synct_credit_refund(self) -> None:
        client = _mollie_client("re_sync", "refunded")
        with patch("payments.refund_service.MollieClient", return_value=client):
            handled = sync_credit_refunds_for_webhook("tr_link_sync")
        self.assertTrue(handled)
        self.refund.refresh_from_db()
        self.assertEqual(self.refund.status, Refund.STATUS_REFUNDED)
        self.credit.refresh_from_db()
        self.assertEqual(self.credit.status, "refunded")

    def test_webhook_tweede_keer_verandert_niets(self) -> None:
        client = _mollie_client("re_sync", "refunded")
        with patch("payments.refund_service.MollieClient", return_value=client):
            sync_credit_refunds_for_webhook("tr_link_sync")
            self.credit.refresh_from_db()
            first = self.credit.refunded_at
            sync_credit_refunds_for_webhook("tr_link_sync")
        self.credit.refresh_from_db()
        self.assertEqual(self.credit.refunded_at, first)

    def test_webhook_mislukt_zichtbaar(self) -> None:
        client = _mollie_client("re_sync", "failed")
        with patch("payments.refund_service.MollieClient", return_value=client):
            sync_credit_refunds_for_webhook("tr_link_sync")
        self.assertEqual(self.credit.status, "refund_failed")

    def test_onbekend_of_incasso_id_niet_afgehandeld(self) -> None:
        self.assertFalse(sync_credit_refunds_for_webhook("tr_onbekend"))
        self.assertFalse(sync_credit_refunds_for_webhook("pl_123"))

    def test_webhook_van_andere_tenant_niet_afgehandeld(self) -> None:
        self.assertFalse(sync_credit_refunds_for_webhook("tr_link_sync", tenant=self.other_tenant))

    def test_mollie_fout_breekt_webhook_niet(self) -> None:
        client = MagicMock()
        client.payments.get.side_effect = RuntimeError("Mollie down")
        with patch("payments.refund_service.MollieClient", return_value=client):
            self.assertTrue(sync_credit_refunds_for_webhook("tr_link_sync"))
        self.refund.refresh_from_db()
        self.assertEqual(self.refund.status, Refund.STATUS_PENDING)

    @override_settings(ALLOWED_HOSTS=["*"])
    def test_factuur_webhook_view_gaat_niet_naar_incasso(self) -> None:
        client = _mollie_client("re_sync", "refunded")
        with (
            patch("payments.refund_service.MollieClient", return_value=client),
            patch(
                "payments.services_direct_debit.process_invoice_direct_debit_webhook"
            ) as direct_debit,
        ):
            response = self.client.post("/api/payments/invoice-webhook/", {"id": "tr_link_sync"})
        self.assertEqual(response.status_code, 200)
        direct_debit.assert_not_called()
        self.credit.refresh_from_db()
        self.assertIsNotNone(self.credit.refunded_at)

    def test_vangnet_synct_open_refunds_van_eigen_tenant(self) -> None:
        client = _mollie_client("re_sync", "refunded")
        with patch("payments.refund_service.MollieClient", return_value=client):
            self.assertEqual(reverify_open_credit_refunds(self.other_tenant), 0)
            self.refund.refresh_from_db()
            self.assertEqual(self.refund.status, Refund.STATUS_PENDING)
            self.assertEqual(reverify_open_credit_refunds(self.tenant), 1)
        self.refund.refresh_from_db()
        self.assertEqual(self.refund.status, Refund.STATUS_REFUNDED)

    def test_vangnet_zonder_sleutel_slaat_over(self) -> None:
        self.tenant.mollie_api_key = ""
        self.tenant.save(update_fields=["mollie_api_key"])
        with patch("payments.refund_service.MollieClient") as client_class:
            reverify_open_credit_refunds(self.tenant)
        client_class.assert_not_called()


class RefreshAndMailCreditNoteTest(CreditRefundSyncBase):
    """Status verversen en de creditmail."""

    def test_verversen_synct_alleen_eigen_refunds(self) -> None:
        client = _mollie_client("re_sync", "refunded")
        with patch("payments.refund_service.MollieClient", return_value=client):
            refresh_credit_refund(self.credit)
        self.credit.refresh_from_db()
        self.assertEqual(self.credit.status, "refunded")

    def test_mail_zonder_adres_false(self) -> None:
        self.credit.recipient_snapshot = {"person": "Boerderij De Wilg"}
        with patch("orders.services.invoice_email.send_credit_note_email") as send:
            self.assertFalse(mail_credit_note(self.credit, actor=self.user))
        send.assert_not_called()

    def test_mail_fout_false_en_credit_blijft(self) -> None:
        self.credit.recipient_snapshot = {"email": "sil@example.com"}
        with patch(
            "orders.services.invoice_email.send_credit_note_email",
            side_effect=RuntimeError("PDF kapot"),
        ):
            self.assertFalse(mail_credit_note(self.credit, actor=self.user))
        self.assertTrue(Invoice.objects.filter(pk=self.credit.pk).exists())

    def test_mail_verstuurd_en_gelogd(self) -> None:
        self.credit.recipient_snapshot = {"email": "sil@example.com"}
        with patch(
            "orders.services.invoice_email.send_credit_note_email", return_value=True
        ) as send:
            self.assertTrue(mail_credit_note(self.credit, actor=self.user))
        self.assertEqual(send.call_args[0][1], "KRS-2026-0112")
        self.assertTrue(
            ActivityLog.objects.filter(target_id=self.credit.pk, action="invoice_sent").exists()
        )

    def test_mailcontext_per_route(self) -> None:
        ctx = credit_refund_mail_context(self.credit)
        self.assertTrue(ctx["refund_via_mollie"])
        self.assertFalse(ctx["original_open"])
        self.assertEqual(ctx["credit_amount_display"], "4,50")
        Refund.objects.filter(credit_note=self.credit).delete()
        self.original.is_paid = False
        self.original.save(update_fields=["is_paid"])
        self.credit.refresh_from_db()
        ctx = credit_refund_mail_context(self.credit)
        self.assertFalse(ctx["refund_via_mollie"])
        self.assertTrue(ctx["original_open"])

    def test_mailcontext_eerder_geld_terug_verandert_niets(self) -> None:
        Refund.objects.filter(credit_note=self.credit).delete()
        Refund.objects.create(
            payment=self.payment, amount=Decimal("5.00"), status=Refund.STATUS_REFUNDED
        )
        ctx = credit_refund_mail_context(self.credit)
        self.assertFalse(ctx["refund_via_mollie"])
        self.assertNotIn("refund_check", ctx)


class DailyRoundFailedRefundTest(CreditRefundSyncBase):
    """Dagronde: mislukte terugstortingen staan in de samenvattingsmail."""

    def _fail(self) -> None:
        self.refund.status = Refund.STATUS_FAILED
        self.refund.metadata = {"mollie_error": "Insufficient balance"}
        self.refund.save(update_fields=["status", "metadata"])

    def test_alleen_mislukte_van_eigen_tenant(self) -> None:
        self.assertEqual(failed_credit_refunds(self.tenant), [])
        self._fail()
        rows = failed_credit_refunds(self.tenant)
        self.assertEqual(
            rows,
            [
                {
                    "invoice_number": "CN-2026-0003",
                    "customer_name": "",
                    "amount": "4,50",
                    "reason": "Insufficient balance",
                }
            ],
        )
        self.assertEqual(failed_credit_refunds(self.other_tenant), [])

    def test_opnieuw_gestart_staat_er_niet_meer_in(self) -> None:
        self._fail()
        Refund.objects.create(
            payment=self.payment,
            amount=Decimal("4.50"),
            credit_note=self.credit,
            status=Refund.STATUS_PENDING,
            mollie_refund_id="re_opnieuw",
        )
        self.assertEqual(failed_credit_refunds(self.tenant), [])

    def test_samenvattingsmail_noemt_mislukte_terugstorting(self) -> None:
        from types import SimpleNamespace

        from django.core import mail

        from orders.services.invoice_email import send_invoice_generation_summary

        self.tenant.notification_email = "bakker@example.nl"
        self.tenant.save(update_fields=["notification_email"])
        self._fail()
        stats = SimpleNamespace(created=0, sent=0, skipped=0, errors=0, invoices=[])
        self.assertTrue(
            send_invoice_generation_summary(
                self.tenant, stats, credit_refund_failures=failed_credit_refunds(self.tenant)
            )
        )
        body = mail.outbox[-1].body
        self.assertIn("Terugstorting mislukt", body)
        self.assertIn("CN-2026-0003", body)
        self.assertIn("€ 4,50 (Insufficient balance)", body)
        self.assertNotIn("conceptfacturen aangemaakt", body)

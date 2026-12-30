"""Status van een creditfactuur: terug te betalen, loopt, mislukt, terugbetaald."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from django.urls import reverse
from django.utils import timezone

from core.constants import INVOICE_STATUS_BADGE_CLASSES, INVOICE_STATUS_LABELS
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Invoice
from payments.models import Payment, Refund


class CreditNoteTestBase(FrozenTimeMixin, MadeFlowTestCase):
    """Origineel (betaald via betaallink) met verstuurde creditfactuur van EUR 22."""

    FIXED_NOW = datetime(2026, 10, 6, 10, 0)

    def _invoice(self, number: str, **kwargs: Any) -> Invoice:
        defaults: dict[str, Any] = {
            "invoice_number": number,
            "tenant": self.tenant,
            "invoice_date": date(2026, 10, 1),
            "due_date": date(2026, 10, 15),
            "total_excl_vat": Decimal("20.18"),
            "total_vat": Decimal("1.82"),
            "total_incl_vat": Decimal("22.00"),
        }
        defaults.update(kwargs)
        return Invoice.objects.create(**defaults)

    def setUp(self) -> None:
        super().setUp()
        self.original = self._invoice("TST-2026-0001", is_paid=True)
        self.credit = self._invoice(
            "CN-2026-0001",
            is_credit_note=True,
            credit_for=self.original,
            due_date=date(2026, 10, 1),
            sent_at=timezone.make_aware(datetime(2026, 10, 1, 9, 0)),
            total_excl_vat=Decimal("-20.18"),
            total_vat=Decimal("-1.82"),
            total_incl_vat=Decimal("-22.00"),
        )
        self.payment = Payment.objects.create(
            invoice=self.original,
            amount=Decimal("22.00"),
            status="paid",
            mollie_payment_id="tr_status_test",
            paid_at=timezone.now(),
        )

    def _refund(self, status: str) -> Refund:
        return Refund.objects.create(
            payment=self.payment, amount=Decimal("22.00"), credit_note=self.credit, status=status
        )


class CreditNoteStatusTest(CreditNoteTestBase):
    """Een creditfactuur is nooit Open, Te laat of Concept."""

    def test_zonder_refund_terug_te_betalen(self) -> None:
        """CN-2026-0002-situatie: verstuurd, vervaldatum voorbij, geen refund."""
        self.assertEqual(self.credit.status, "refund_open")
        self.assertFalse(self.credit.is_overdue)

    def test_lopende_refund(self) -> None:
        for status in (Refund.STATUS_QUEUED, Refund.STATUS_PENDING, Refund.STATUS_PROCESSING):
            with self.subTest(status=status):
                Refund.objects.filter(credit_note=self.credit).delete()
                self._refund(status)
                self.assertEqual(self.credit.status, "refund_running")

    def test_mislukte_refund(self) -> None:
        for status in (Refund.STATUS_FAILED, Refund.STATUS_CANCELED):
            with self.subTest(status=status):
                Refund.objects.filter(credit_note=self.credit).delete()
                self._refund(status)
                self.assertEqual(self.credit.status, "refund_failed")

    def test_geslaagde_refund(self) -> None:
        self._refund(Refund.STATUS_REFUNDED)
        self.assertEqual(self.credit.status, "refunded")

    def test_laatste_refund_telt(self) -> None:
        """Mislukt, daarna opnieuw geprobeerd: de nieuwe poging bepaalt de status."""
        self._refund(Refund.STATUS_FAILED)
        self._refund(Refund.STATUS_PENDING)
        self.assertEqual(self.credit.status, "refund_running")

    def test_refunded_at_wint(self) -> None:
        """Zelf overgemaakt na een mislukte refund: terugbetaald."""
        self._refund(Refund.STATUS_FAILED)
        self.credit.refunded_at = timezone.now()
        self.assertEqual(self.credit.status, "refunded")

    def test_gewone_factuur_ongewijzigd(self) -> None:
        unpaid = self._invoice(
            "TST-2026-0002",
            due_date=date(2026, 10, 1),
            sent_at=timezone.make_aware(datetime(2026, 10, 1, 9, 0)),
        )
        self.assertEqual(unpaid.status, "overdue")
        self.assertEqual(self.original.status, "paid")

    def test_labels_en_badges(self) -> None:
        expected = {
            "refund_open": ("Terug te betalen", "badge--warning"),
            "refund_running": ("Terugstorting loopt", "badge--neutral"),
            "refund_failed": ("Terugstorting mislukt", "badge--danger"),
            "refunded": ("Terugbetaald", "badge--success"),
        }
        for status, (label, badge) in expected.items():
            self.assertEqual(INVOICE_STATUS_LABELS[status], label)
            self.assertEqual(INVOICE_STATUS_BADGE_CLASSES[status], badge)

    def test_status_uit_prefetch_zonder_extra_queries(self) -> None:
        for number in range(2, 6):
            credit = self._invoice(
                f"CN-2026-000{number}", is_credit_note=True, credit_for=self.original
            )
            Refund.objects.create(payment=self.payment, amount=Decimal("1.00"), credit_note=credit)
        credits = list(
            Invoice.objects.filter(tenant=self.tenant, is_credit_note=True).prefetch_related(
                "credit_refunds"
            )
        )
        with self.assertNumQueries(0):
            statuses = [credit.status for credit in credits]
        self.assertEqual(statuses.count("refund_running"), 4)
        self.assertEqual(statuses.count("refund_open"), 1)

    def test_due_date_in_verleden_nooit_overdue(self) -> None:
        self.credit.due_date = timezone.localdate() - timedelta(days=30)
        self.assertNotEqual(self.credit.status, "overdue")


class CreditNoteDetailActionsTest(CreditNoteTestBase):
    """Detailpagina: creditfactuur toont de terugbetaal-status, geen herinnering of betaallink."""

    def _detail(self, invoice: Invoice) -> str:
        response = self.client.get(reverse("orders:invoice_detail", args=[invoice.pk]))
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_verstuurde_credit_zonder_herinnering(self) -> None:
        html = self._detail(self.credit)
        self.assertIn("Terug te betalen", html)
        self.assertNotIn('@click="doSendReminder()"', html)
        self.assertNotIn('onclick="markPaid()"', html)
        self.assertIn(reverse("orders:invoice_pdf", args=[self.credit.pk]), html)

    def test_onverstuurde_credit_kan_verstuurd_worden(self) -> None:
        self.credit.sent_at = None
        self.credit.save(update_fields=["sent_at"])
        html = self._detail(self.credit)
        self.assertIn("sendInvoice()", html)
        self.assertNotIn('onclick="deleteDraft()"', html)

    def test_detail_toont_regel_en_knop_per_status(self) -> None:
        html = self._detail(self.credit)
        self.assertIn("Maak € 22,00 over naar", html)
        self.assertIn("onder vermelding van CN-2026-0001", html)
        self.assertIn("creditRefund('terugbetaald')", html)
        self.assertNotIn("creditRefund('opnieuw')", html)

        self._refund(Refund.STATUS_FAILED)
        html = self._detail(self.credit)
        self.assertIn("Mollie kon € 22,00 niet terugstorten.", html)
        self.assertIn("creditRefund('opnieuw')", html)
        self.assertIn("Zelf overgemaakt", html)

    def test_betaalde_factuur_kan_correctie_krijgen_met_mailvinkje(self) -> None:
        self.original.recipient_snapshot = {
            "person": "Boerderij De Wilg",
            "email": "sil@example.com",
        }
        self.original.save(update_fields=["recipient_snapshot"])
        html = self._detail(self.original)
        self.assertIn('@click="startCorrection()"', html)
        self.assertIn("Creditfactuur nu naar de klant mailen", html)
        self.assertIn("hasEmail: true", html)
        self.assertIn(reverse("orders:credit_note_route_preview", args=[self.original.pk]), html)

    def test_zonder_email_vinkje_uit(self) -> None:
        self.original.recipient_snapshot = {"person": "Boerderij De Wilg"}
        self.original.save(update_fields=["recipient_snapshot"])
        html = self._detail(self.original)
        self.assertIn("hasEmail: false", html)
        self.assertIn("sendMail: false", html)
        self.assertIn("Geen e-mailadres bekend", html)

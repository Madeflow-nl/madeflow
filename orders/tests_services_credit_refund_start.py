"""Creditfactuur aanmaken start direct de terugbetaling."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.utils import timezone
from mollie.api.error import Error as MollieError

from core.models import ActivityLog
from core.test_base import MadeFlowTestCase
from orders.models import Invoice
from orders.services.credit_refund_route import REASON_UNPAID
from orders.services.credit_refund_service import (
    create_credit_note_with_refund,
    start_credit_refund,
)
from payments.models import Payment, Refund

CORRECTION = [{"line_index": 0, "new_quantity": 3}]  # 2 broden van EUR 5,45 terug


def _mollie_client(*, refund_status: str = "pending", error: Exception | None = None) -> MagicMock:
    client = MagicMock()
    mollie_payment = MagicMock()
    mollie_payment.refunds.list.return_value = []
    if error is not None:
        mollie_payment.refunds.create.side_effect = error
    else:
        mollie_refund = MagicMock(spec=["id", "status"])
        mollie_refund.id = "re_start"
        mollie_refund.status = refund_status
        mollie_payment.refunds.create.return_value = mollie_refund
    client.payments.get.return_value = mollie_payment
    return client


class CreditRefundStartTest(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.is_demo = False
        self.tenant.mollie_api_key = "test_start_key"
        self.tenant.save(update_fields=["is_demo", "mollie_api_key"])

    def _invoice(self, **kwargs: Any) -> Invoice:
        defaults: dict[str, Any] = {
            "invoice_number": "KRS-2026-0112",
            "tenant": self.tenant,
            "invoice_date": date(2026, 10, 1),
            "due_date": date(2026, 10, 15),
            "total_excl_vat": Decimal("25.00"),
            "total_vat": Decimal("2.25"),
            "total_incl_vat": Decimal("27.25"),
            "line_items": [
                {
                    "product_name": "Brood",
                    "quantity": 5,
                    "unit_price": "5.00",
                    "tax_rate": "0.0900",
                    "line_total": "25.00",
                    "line_tax": "2.25",
                    "is_shipping": False,
                }
            ],
            "recipient_snapshot": {"person": "Boerderij De Wilg", "email": "sil@example.com"},
            "sent_at": timezone.now(),
        }
        defaults.update(kwargs)
        return Invoice.objects.create(**defaults)

    def _paid_invoice(self) -> tuple[Invoice, Payment]:
        invoice = self._invoice(is_paid=True, paid_at=timezone.now())
        payment = Payment.objects.create(
            invoice=invoice,
            amount=Decimal("27.25"),
            status="paid",
            mollie_payment_id="tr_start",
            method="ideal",
            paid_at=timezone.now(),
        )
        return invoice, payment

    def _create(
        self, original: Invoice, client: MagicMock, correction: list[dict[str, int]] | None = None
    ) -> tuple[Invoice, Any]:
        with patch("payments.refund_service.MollieClient", return_value=client):
            credit, route, _is_new = create_credit_note_with_refund(
                original, correction or CORRECTION, reason="Twee broden te veel", actor=self.user
            )
        return credit, route

    def test_betaalde_factuur_mollie_refund_gestart(self) -> None:
        original, payment = self._paid_invoice()
        client = _mollie_client()
        credit, route = self._create(original, client)
        self.assertTrue(route.is_mollie)
        refund = Refund.objects.get(credit_note=credit)
        self.assertEqual(refund.payment, payment)
        self.assertEqual(refund.amount, abs(credit.total_incl_vat))
        self.assertEqual(refund.mollie_refund_id, "re_start")
        self.assertEqual(credit.status, "refund_running")

    def test_onbetaalde_factuur_handmatig(self) -> None:
        original = self._invoice()
        client = _mollie_client()
        credit, route = self._create(original, client)
        self.assertFalse(route.is_mollie)
        self.assertEqual(route.reason, REASON_UNPAID)
        self.assertFalse(Refund.objects.filter(credit_note=credit).exists())
        self.assertEqual(credit.status, "refund_open")
        client.payments.get.assert_not_called()

    def test_tweede_credit_wacht_achter_lopende_refund(self) -> None:
        original, payment = self._paid_invoice()
        client = _mollie_client()
        first, _route = self._create(original, client)
        second, route = self._create(original, client, [{"line_index": 0, "new_quantity": 4}])
        self.assertTrue(route.is_mollie)
        waiting = Refund.objects.get(credit_note=second)
        self.assertEqual(waiting.status, Refund.STATUS_QUEUED)
        self.assertIsNone(waiting.mollie_refund_id)
        self.assertTrue(waiting.metadata["waiting_for_active_refund"])
        self.assertEqual(second.status, "refund_running")
        create = client.payments.get.return_value.refunds.create
        self.assertEqual(create.call_count, 1)
        # Samen nooit meer dan de betaling.
        total = sum(r.amount for r in Refund.objects.filter(payment=payment))
        self.assertLessEqual(total, payment.amount)

    def test_start_twee_keer_is_een_refund(self) -> None:
        original, _payment = self._paid_invoice()
        client = _mollie_client()
        credit, _route = self._create(original, client)
        with patch("payments.refund_service.MollieClient", return_value=client):
            start_credit_refund(credit, actor=self.user)
        self.assertEqual(Refund.objects.filter(credit_note=credit).count(), 1)
        self.assertEqual(client.payments.get.return_value.refunds.create.call_count, 1)

    def test_mollie_weigert_credit_bestaat_status_mislukt(self) -> None:
        original, _payment = self._paid_invoice()
        client = _mollie_client(error=MollieError("Insufficient balance"))
        credit, route = self._create(original, client)
        self.assertTrue(route.is_mollie)
        self.assertTrue(Invoice.objects.filter(pk=credit.pk).exists())
        self.assertEqual(Refund.objects.get(credit_note=credit).status, Refund.STATUS_FAILED)
        self.assertEqual(credit.status, "refund_failed")

    def test_geen_sleutel_dan_handmatig_zonder_refund(self) -> None:
        original, _payment = self._paid_invoice()
        self.tenant.mollie_api_key = ""
        self.tenant.save(update_fields=["mollie_api_key"])
        original.refresh_from_db()
        credit, route = self._create(original, _mollie_client())
        self.assertFalse(route.is_mollie)
        self.assertEqual(credit.status, "refund_open")

    def test_activiteiten_gelogd(self) -> None:
        original, _payment = self._paid_invoice()
        credit, _route = self._create(original, _mollie_client())
        actions = set(
            ActivityLog.objects.filter(tenant=self.tenant, target_id=credit.pk).values_list(
                "action", flat=True
            )
        )
        self.assertEqual(actions, {"credit_note_created", "credit_refund_started"})

    def test_handmatig_gelogd(self) -> None:
        credit, _route = self._create(self._invoice(), _mollie_client())
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, target_id=credit.pk, action="credit_refund_manual"
            ).exists()
        )

    def test_gewone_factuur_kan_niet_starten(self) -> None:
        with self.assertRaises(ValueError):
            start_credit_refund(self._invoice())

    def test_dubbel_ingediend_geeft_dezelfde_creditfactuur(self) -> None:
        """Verloren antwoord of tweede tabblad: geen tweede creditfactuur, geen tweede refund."""
        original, _payment = self._paid_invoice()
        client = _mollie_client()
        with patch("payments.refund_service.MollieClient", return_value=client):
            first = create_credit_note_with_refund(original, CORRECTION, reason="x")
            second = create_credit_note_with_refund(original, CORRECTION, reason="x")
        self.assertTrue(first.is_new)
        self.assertFalse(second.is_new)
        self.assertEqual(second.credit_note, first.credit_note)
        self.assertEqual(Invoice.objects.filter(credit_for=original).count(), 1)
        self.assertEqual(client.payments.get.return_value.refunds.create.call_count, 1)

    def test_zelfde_correctie_later_is_een_nieuwe(self) -> None:
        from datetime import timedelta

        from django.utils import timezone

        original, _payment = self._paid_invoice()
        first, _route = self._create(original, _mollie_client())
        Invoice.objects.filter(pk=first.pk).update(created_at=timezone.now() - timedelta(minutes=3))
        second, _route = self._create(original, _mollie_client())
        self.assertNotEqual(second.pk, first.pk)

    def test_preview_bedrag_is_gelijk_aan_creditfactuur(self) -> None:
        from orders.services.credit_note_service import preview_credit_note_total

        for n, correction in enumerate(
            (
                [{"line_index": 0, "new_quantity": 4}],
                CORRECTION,
                [{"line_index": 0, "new_quantity": 0}],
            )
        ):
            with self.subTest(correction=correction):
                original = self._invoice(invoice_number=f"KRS-2026-09{n}")
                preview = preview_credit_note_total(original, correction)
                self.assertFalse(Invoice.objects.filter(credit_for=original).exists())
                credit, _route = self._create(original, _mollie_client(), correction)
                self.assertEqual(preview, credit.total_incl_vat)

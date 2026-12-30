"""Route-keuze voor terugstorten van een creditfactuur: Mollie of handmatig."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.utils import timezone

from core.test_base import TwoTenantTestCase
from orders.models import Invoice, Order, PickupLocation
from orders.services.credit_refund_route import (
    REASON_BITCOIN,
    REASON_COUNTER,
    REASON_DIRECT_DEBIT,
    REASON_NO_KEY,
    REASON_NOT_FOUND,
    REASON_NOT_MOLLIE,
    REASON_REMAINDER,
    REASON_UNPAID,
    earlier_refunded_amount,
    manual_route,
    preview_credit_refund_route,
    resolve_credit_refund_route,
)
from payments.models import Payment, Refund

FETCH = "orders.services.credit_refund_route._fetch_payment_link_payments"


def _link_payment(tr_id: str = "tr_link", value: str = "22.00", **extra: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": tr_id,
        "status": "paid",
        "amount": {"currency": "EUR", "value": value},
        "method": "ideal",
        "paidAt": "2026-10-02T10:00:00+00:00",
    }
    data.update(extra)
    return data


class CreditRefundRouteTest(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.is_demo = False
        self.tenant.mollie_api_key = "test_route_key"
        self.tenant.save(update_fields=["is_demo", "mollie_api_key"])
        self.amount = Decimal("22.00")

    def _invoice(self, number: str = "KRS-2026-0105", **kwargs: Any) -> Invoice:
        defaults: dict[str, Any] = {
            "invoice_number": number,
            "tenant": self.tenant,
            "invoice_date": date(2026, 10, 1),
            "due_date": date(2026, 10, 15),
            "total_excl_vat": Decimal("20.18"),
            "total_vat": Decimal("1.82"),
            "total_incl_vat": Decimal("22.00"),
            "is_paid": True,
            "paid_at": timezone.now(),
        }
        defaults.update(kwargs)
        return Invoice.objects.create(**defaults)

    def _invoice_payment(self, invoice: Invoice, **kwargs: Any) -> Payment:
        defaults: dict[str, Any] = {
            "invoice": invoice,
            "amount": Decimal("22.00"),
            "status": "paid",
            "mollie_payment_id": f"tr_{invoice.invoice_number}",
            "paid_at": timezone.now(),
        }
        defaults.update(kwargs)
        return Payment.objects.create(**defaults)

    def _webshop_order_invoice(self, method: str = "ideal") -> tuple[Invoice, Payment]:
        location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("22.00"),
            pickup_date=date(2026, 10, 1),
            pickup_location=location,
        )
        payment = Payment.objects.create(
            order=order,
            amount=Decimal("22.00"),
            status="paid",
            mollie_payment_id="tr_webshop",
            method=method,
            paid_at=timezone.now(),
        )
        invoice = self._invoice()
        invoice.orders.add(order)
        return invoice, payment

    def _both(self, invoice: Invoice, amount: Decimal | None = None) -> list[Any]:
        amount = amount or self.amount
        return [
            preview_credit_refund_route(invoice, amount),
            resolve_credit_refund_route(invoice, amount),
        ]

    # --- Mollie ---------------------------------------------------------

    def test_webshop_order_betaald_via_mollie(self) -> None:
        invoice, payment = self._webshop_order_invoice()
        preview, route = self._both(invoice)
        self.assertTrue(preview.is_mollie)
        self.assertTrue(route.is_mollie)
        self.assertEqual(route.payment, payment)

    def test_factuur_betaalpagina_via_mollie(self) -> None:
        invoice = self._invoice()
        payment = self._invoice_payment(invoice)
        route = resolve_credit_refund_route(invoice, self.amount)
        self.assertEqual(route.payment, payment)

    def test_betaallink_legt_payment_vast_en_is_idempotent(self) -> None:
        invoice = self._invoice(mollie_payment_link_id="pl_123")
        self.assertTrue(preview_credit_refund_route(invoice, self.amount).is_mollie)
        with patch(FETCH, return_value=[_link_payment()]) as fetch:
            first = resolve_credit_refund_route(invoice, self.amount)
            second = resolve_credit_refund_route(invoice, self.amount)
        self.assertTrue(first.is_mollie)
        assert first.payment is not None
        self.assertEqual(first.payment.mollie_payment_id, "tr_link")
        self.assertEqual(first.payment.invoice, invoice)
        self.assertEqual(first.payment.status, "paid")
        self.assertEqual(first.payment.amount, Decimal("22.00"))
        self.assertEqual(second.payment, first.payment)
        self.assertEqual(Payment.objects.filter(mollie_payment_id="tr_link").count(), 1)
        # Tweede keer bestaat de Payment-rij al: geen nieuwe Mollie-call nodig.
        self.assertEqual(fetch.call_count, 1)

    # --- Handmatig ------------------------------------------------------

    def test_onbetaald_handmatig(self) -> None:
        invoice = self._invoice(is_paid=False, paid_at=None, mollie_payment_link_id="pl_1")
        for route in self._both(invoice):
            self.assertFalse(route.is_mollie)
            self.assertEqual(route.reason, REASON_UNPAID)

    def test_overschrijving_of_contant_handmatig(self) -> None:
        invoice = self._invoice()
        for route in self._both(invoice):
            self.assertFalse(route.is_mollie)
            self.assertEqual(route.reason, REASON_NOT_MOLLIE)

    def test_incasso_altijd_handmatig(self) -> None:
        invoice = self._invoice()
        self._invoice_payment(invoice, method="directdebit")
        for route in self._both(invoice):
            self.assertFalse(route.is_mollie)
            self.assertEqual(route.reason, REASON_DIRECT_DEBIT)

    def test_bitcoin_handmatig(self) -> None:
        invoice = self._invoice()
        self._invoice_payment(invoice, mollie_payment_id=None, btcpay_invoice_id="btc_1")
        for route in self._both(invoice):
            self.assertEqual(route.reason, REASON_BITCOIN)

    def test_toonbank_handmatig(self) -> None:
        invoice, _payment = self._webshop_order_invoice(method="pointofsale")
        for route in self._both(invoice):
            self.assertEqual(route.reason, REASON_COUNTER)

    def test_geen_mollie_sleutel_handmatig(self) -> None:
        invoice, _payment = self._webshop_order_invoice()
        self.tenant.mollie_api_key = ""
        self.tenant.save(update_fields=["mollie_api_key"])
        invoice.refresh_from_db()
        for route in self._both(invoice):
            self.assertEqual(route.reason, REASON_NO_KEY)

    def test_restant_te_laag_handmatig(self) -> None:
        invoice, payment = self._webshop_order_invoice()
        earlier_credit = self._invoice(
            "CN-2026-0001", is_credit_note=True, credit_for=invoice, is_paid=False
        )
        Refund.objects.create(
            payment=payment, amount=Decimal("20.00"), status="pending", credit_note=earlier_credit
        )
        for route in self._both(invoice, Decimal("4.50")):
            self.assertFalse(route.is_mollie)
            self.assertEqual(route.reason, REASON_REMAINDER)

    def test_annulering_al_teruggestort_dan_geen_ruimte(self) -> None:
        invoice, payment = self._webshop_order_invoice()
        Refund.objects.create(payment=payment, amount=Decimal("20.00"), status="pending")
        for route in self._both(invoice, Decimal("4.50")):
            self.assertFalse(route.is_mollie)
            self.assertEqual(route.reason, REASON_REMAINDER)

    def test_mislukte_refund_telt_niet_mee_voor_ruimte(self) -> None:
        invoice, payment = self._webshop_order_invoice()
        Refund.objects.create(payment=payment, amount=Decimal("22.00"), status="failed")
        self.assertTrue(resolve_credit_refund_route(invoice, self.amount).is_mollie)

    def test_betaallink_mollie_fout_handmatig(self) -> None:
        invoice = self._invoice(mollie_payment_link_id="pl_123")
        with patch(FETCH, side_effect=RuntimeError("Mollie down")):
            route = resolve_credit_refund_route(invoice, self.amount)
        self.assertFalse(route.is_mollie)
        self.assertEqual(route.reason, REASON_NOT_FOUND)
        self.assertFalse(Payment.objects.filter(invoice=invoice).exists())

    def test_betaallink_zonder_betaalde_betaling_handmatig(self) -> None:
        invoice = self._invoice(mollie_payment_link_id="pl_123")
        with patch(FETCH, return_value=[_link_payment(status="open")]):
            route = resolve_credit_refund_route(invoice, self.amount)
        self.assertEqual(route.reason, REASON_NOT_FOUND)

    # --- Misbruik -------------------------------------------------------

    def test_betaallink_tr_id_van_andere_factuur_geweigerd(self) -> None:
        other_original = Invoice.objects.create(
            invoice_number="OTH-2026-0001",
            tenant=self.other_tenant,
            invoice_date=date(2026, 10, 1),
            due_date=date(2026, 10, 15),
            total_excl_vat=Decimal("20.18"),
            total_vat=Decimal("1.82"),
            total_incl_vat=Decimal("22.00"),
            is_paid=True,
        )
        self._invoice_payment(other_original, mollie_payment_id="tr_link")
        invoice = self._invoice(mollie_payment_link_id="pl_123")
        with patch(FETCH, return_value=[_link_payment()]):
            route = resolve_credit_refund_route(invoice, self.amount)
        self.assertFalse(route.is_mollie)
        self.assertEqual(route.reason, REASON_NOT_FOUND)

    def test_betaallink_in_andere_valuta_handmatig(self) -> None:
        invoice = self._invoice(mollie_payment_link_id="pl_123")
        payment = _link_payment(amount={"currency": "USD", "value": "22.00"})
        with patch(FETCH, return_value=[payment]):
            route = resolve_credit_refund_route(invoice, self.amount)
        self.assertFalse(route.is_mollie)

    def test_manual_route_draagt_reden(self) -> None:
        route = manual_route(REASON_UNPAID)
        self.assertFalse(route.is_mollie)
        self.assertEqual(route.reason, REASON_UNPAID)
        self.assertIsNone(route.payment)

    def test_deel_al_terug_aan_de_kassa_met_ruimte_gewoon_mollie(self) -> None:
        """Creditfactuur = terugbetaling: met ruimte gaat het via Mollie; de bakker zag het vooraf."""
        invoice, payment = self._webshop_order_invoice()
        Refund.objects.create(payment=payment, amount=Decimal("5.45"), status="refunded")
        self.assertTrue(resolve_credit_refund_route(invoice, Decimal("5.45")).is_mollie)
        self.assertEqual(earlier_refunded_amount(invoice), Decimal("5.45"))

    def test_earlier_refunded_amount(self) -> None:
        invoice, payment = self._webshop_order_invoice()
        self.assertEqual(earlier_refunded_amount(invoice), Decimal("0"))
        Refund.objects.create(payment=payment, amount=Decimal("1.00"), status="failed")
        self.assertEqual(earlier_refunded_amount(invoice), Decimal("0"))
        Refund.objects.create(payment=payment, amount=Decimal("1.50"), status="refunded")
        self.assertEqual(earlier_refunded_amount(invoice), Decimal("1.50"))

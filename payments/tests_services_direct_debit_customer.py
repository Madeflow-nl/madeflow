"""De Mollie-klant achter een machtiging (PLAN_HERHALING_INCASSO COMMIT_5).

Een machtiging hangt bij Mollie aan de klant, niet aan de betaling. Zonder dit
id kan er later niets afgeschreven worden, dus het moet er precies één keer
komen en daarna blijven staan.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from customers.models import Customer
from orders.models import Order
from payments.models import Payment
from payments.services import PaymentService
from payments.services_direct_debit import ensure_mollie_customer

_TEST_KEY = "test_aBcD1234567890aBcD1234567890xy"
_SERVICE = "payments.services.PaymentService"


class EnsureMollieCustomerTests(MadeFlowTestCase):
    """Idempotent: één keer aanmaken, daarna alleen nog lezen."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = _TEST_KEY
        self.tenant.save(update_fields=["mollie_api_key"])
        self.customer.email = "marieke@example.com"
        self.customer.save(update_fields=["email"])

    def _mock_service(self, mock_cls: MagicMock, customer_id: str = "cst_abc") -> MagicMock:
        service = MagicMock()
        service.client.customers.create.return_value = MagicMock(id=customer_id)
        mock_cls.return_value = service
        return service

    def test_maakt_de_klant_een_keer_aan_en_bewaart_het_id(self) -> None:
        with patch(_SERVICE) as mock_cls:
            service = self._mock_service(mock_cls)
            eerste = ensure_mollie_customer(self.customer, self.tenant)

        self.assertEqual(eerste, "cst_abc")
        service.client.customers.create.assert_called_once()
        opnieuw = Customer.objects.for_tenant(self.tenant).get(pk=self.customer.pk)
        self.assertEqual(opnieuw.mollie_customer_id, "cst_abc")

    def test_bestaand_id_raakt_mollie_niet_aan(self) -> None:
        self.customer.mollie_customer_id = "cst_bestaat"
        self.customer.save(update_fields=["mollie_customer_id"])
        with patch(_SERVICE) as mock_cls:
            resultaat = ensure_mollie_customer(self.customer, self.tenant)
        self.assertEqual(resultaat, "cst_bestaat")
        mock_cls.assert_not_called()


class CreatePaymentSequenceTypeTests(MadeFlowTestCase):
    """De first-betaling draagt de machtiging; zonder klant mag hij niet bestaan."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = _TEST_KEY
        self.tenant.save(update_fields=["mollie_api_key"])
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("8.72"),
        )

    def test_first_payment_stuurt_sequence_type_en_klant_mee(self) -> None:
        service = PaymentService(tenant=self.tenant)
        with patch.object(service, "client") as client:
            client.payments.create.return_value = MagicMock(
                id="tr_abc", checkout_url="https://mollie.test/pay"
            )
            service.create_payment(
                order=self.order,
                redirect_url="https://shop.test/terug/",
                webhook_url="https://shop.test/api/payments/webhook/",
                sequence_type="first",
                mollie_customer_id="cst_abc",
                method="ideal",
            )

        payload = client.payments.create.call_args.args[0]
        self.assertEqual(payload["sequenceType"], "first")
        self.assertEqual(payload["customerId"], "cst_abc")
        self.assertEqual(payload["method"], "ideal")

    def test_zonder_sequence_type_blijft_de_payload_ongewijzigd(self) -> None:
        """Bestaand gedrag: een gewone betaling krijgt geen extra velden."""
        service = PaymentService(tenant=self.tenant)
        with patch.object(service, "client") as client:
            client.payments.create.return_value = MagicMock(
                id="tr_def", checkout_url="https://mollie.test/pay"
            )
            service.create_payment(
                order=self.order,
                redirect_url="https://shop.test/terug/",
                webhook_url="https://shop.test/api/payments/webhook/",
            )

        payload = client.payments.create.call_args.args[0]
        self.assertNotIn("sequenceType", payload)
        self.assertNotIn("customerId", payload)
        self.assertNotIn("method", payload)

    def test_first_zonder_klant_weigert_voor_de_mollie_call(self) -> None:
        """Fail-closed: wel geld, geen machtiging zou pas maanden later opvallen."""
        service = PaymentService(tenant=self.tenant)
        with patch.object(service, "client") as client, self.assertRaises(ValueError):
            service.create_payment(
                order=self.order,
                redirect_url="https://shop.test/terug/",
                webhook_url="https://shop.test/api/payments/webhook/",
                sequence_type="first",
            )
        client.payments.create.assert_not_called()
        self.assertEqual(Payment.objects.filter(order=self.order).count(), 0)


class CreatePaymentPrecreatedRecordTests(MadeFlowTestCase):
    """Vooraf aangemaakt record (PLAN_VASTE_BESTELLING_ALS_GAST COMMIT_08)."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = _TEST_KEY
        self.tenant.save(update_fields=["mollie_api_key"])
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("8.72"),
        )

    def _call(self, service: PaymentService, payment: Payment) -> Any:
        return service.create_payment(
            order=self.order,
            redirect_url="https://shop.test/terug/",
            webhook_url="https://shop.test/api/payments/webhook/",
            sequence_type="first",
            mollie_customer_id="cst_abc",
            method="ideal",
            payment=payment,
        )

    def test_gebruikt_het_vooraf_aangemaakte_record(self) -> None:
        vooraf = Payment.objects.create(order=self.order, amount=self.order.total, status="pending")
        service = PaymentService(tenant=self.tenant)
        with patch.object(service, "client") as client:
            client.payments.create.return_value = MagicMock(
                id="tr_vooraf", checkout_url="https://mollie.test/pay"
            )
            payment, url = self._call(service, vooraf)

        self.assertEqual(payment.pk, vooraf.pk)
        self.assertEqual(url, "https://mollie.test/pay")
        self.assertEqual(Payment.objects.filter(order=self.order).count(), 1)
        vooraf.refresh_from_db()
        self.assertEqual(vooraf.mollie_payment_id, "tr_vooraf")

    def test_weigert_een_record_dat_niet_past_voor_de_mollie_call(self) -> None:
        andere = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("8.72"),
        )
        gevallen = {
            "andere order": {"order": andere, "amount": Decimal("8.72")},
            "ander bedrag": {"order": self.order, "amount": Decimal("1.00")},
            "al gebruikt": {
                "order": self.order,
                "amount": Decimal("8.72"),
                "mollie_payment_id": "tr_x",
            },
            "niet pending": {"order": self.order, "amount": Decimal("8.72"), "status": "paid"},
        }
        service = PaymentService(tenant=self.tenant)
        for naam, velden in gevallen.items():
            with self.subTest(naam):
                record = Payment.objects.create(**{"status": "pending", **velden})
                with patch.object(service, "client") as client, self.assertRaises(ValueError):
                    self._call(service, record)
                client.payments.create.assert_not_called()

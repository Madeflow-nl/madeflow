"""Gewone betaling en bijbetaling volgen de ordertaal richting Mollie (COMMIT_80, 80C001)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order
from payments.language import ProviderLocaleError
from payments.models import Payment
from payments.services import PaymentService


@patch("payments.services.MollieClient")
class PaymentLanguageTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_mollie_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        self.teller = 0

    def order(self, language: str, total: str = "12.34") -> Order:
        self.teller += 1
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_number=f"PAY-TAAL-{self.teller}",
            order_date=timezone.now(),
            total=Decimal(total),
            status="pending",
            payment_method="mollie",
            language=language,
        )

    def body(self, mock_cls: MagicMock, order: Order, **extra: Any) -> dict[str, Any]:
        mollie = MagicMock()
        mollie.payments.create.return_value = MagicMock(
            id=f"tr_{order.pk}", checkout_url="https://m/x"
        )
        mock_cls.return_value = mollie
        PaymentService(tenant=self.tenant).create_payment(
            order=order,
            redirect_url="https://example.com/return/",
            webhook_url="https://example.com/webhook/",
            **extra,
        )
        mollie.payments.create.assert_called_once()
        return dict(mollie.payments.create.call_args.args[0])

    def test_french_and_german_payload_differs_only_in_locale(self, mock_cls: MagicMock) -> None:
        dutch = self.body(mock_cls, self.order("nl"))
        # 80C001: ook NL expliciet, zodat Mollie niet op de browsertaal kiest.
        self.assertEqual(dutch.pop("locale"), "nl_NL")
        for taal, locale in (("fr", "fr_FR"), ("de", "de_DE"), ("en", "en_GB")):
            with self.subTest(taal=taal):
                other = self.body(mock_cls, self.order(taal))
                self.assertEqual(other.pop("locale"), locale)
                other["metadata"] = dutch["metadata"]
                other["description"] = dutch["description"]
                self.assertEqual(other, dutch)

    def test_bank_transfer_and_first_payment_keep_method_and_sequence(
        self, mock_cls: MagicMock
    ) -> None:
        overschrijving = self.body(mock_cls, self.order("nl"), method="banktransfer")
        self.assertEqual(overschrijving["method"], "banktransfer")
        # Eén NL-rekeningnummer voor NL-klanten, ongeacht de browsertaal (besluit 3a).
        self.assertEqual(overschrijving["locale"], "nl_NL")
        eerste = self.body(
            mock_cls,
            self.order("de"),
            sequence_type="first",
            mollie_customer_id="cst_1",
            method="banktransfer",
        )
        self.assertEqual(
            (eerste["sequenceType"], eerste["customerId"], eerste["method"], eerste["locale"]),
            ("first", "cst_1", "banktransfer", "de_DE"),
        )
        self.assertEqual(eerste["amount"], {"currency": "EUR", "value": "12.34"})

    def test_top_up_follows_order_language_with_exact_amount(self, mock_cls: MagicMock) -> None:
        order = self.order("fr", total="30.00")
        bijbetaling = self.body(
            mock_cls, order, amount=Decimal("4.50"), description="Bijbetaling bestelling X"
        )
        self.assertEqual(bijbetaling["amount"], {"currency": "EUR", "value": "4.50"})
        self.assertEqual(bijbetaling["locale"], "fr_FR")
        self.assertEqual(Payment.objects.get(order=order).amount, Decimal("4.50"))

    def test_unknown_order_language_fails_before_mollie_and_payment_row(
        self, mock_cls: MagicMock
    ) -> None:
        mollie = MagicMock()
        mock_cls.return_value = mollie
        order = self.order("nl")
        Order.objects.filter(pk=order.pk).update(language="nl")
        order.language = "es"
        with self.assertRaises(ProviderLocaleError):
            PaymentService(tenant=self.tenant).create_payment(
                order=order,
                redirect_url="https://example.com/return/",
                webhook_url="https://example.com/webhook/",
            )
        mollie.payments.create.assert_not_called()
        self.assertFalse(Payment.objects.filter(order=order).exists())

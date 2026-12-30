"""Afhalen in delen: contant, pin, QR en bitcoin voor een deel; de rest blijft staan."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch

from core.test_base import MadeFlowTestCase
from kassa.services.checkout import qr_sale_state
from kassa.services.pickup import (
    PickupSettleError,
    cancel_qr_for_pickup,
    settle_pickup,
    start_qr_for_pickup,
)
from kassa.tests_afhaal import _make_pickup_order, _mollie_create_mock
from orders.services.order_creation_flow import finalize_kassa_pickup_after_payment
from payments.models import Payment


class AfhaalInDelenTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_mock_key"  # noqa: S105
        self.tenant.save(update_fields=["mollie_api_key"])

    def _deel(self, order_id: int, methode: str, bedrag: str) -> str:
        return settle_pickup(
            tenant=self.tenant,
            order_id=order_id,
            action="settle_and_pickup",
            method=methode,
            amount=Decimal(bedrag),
        ).status

    def test_contant_dan_pin_rondt_pas_bij_het_laatste_deel_af(self) -> None:
        order = _make_pickup_order(self.tenant, self.customer, total="10.00")

        self.assertEqual(self._deel(order.pk, "contant", "4.00"), "ready_pickup")
        order.refresh_from_db()
        self.assertEqual(order.outstanding_balance, Decimal("6.00"))
        self.assertEqual(self._deel(order.pk, "pin", "6.00"), "completed")
        self.assertEqual(
            sorted(order.payments.values_list("method", "amount")),
            [("contant", Decimal("4.00")), ("pin", Decimal("6.00"))],
        )

    def test_meer_dan_er_openstaat_weigert(self) -> None:
        order = _make_pickup_order(self.tenant, self.customer, total="10.00")

        with self.assertRaises(PickupSettleError):
            self._deel(order.pk, "contant", "11.00")
        self.assertFalse(order.payments.exists())

    @patch("payments.services.MollieClient")
    def test_qr_voor_een_deel_en_de_webhook_laat_de_bestelling_staan(
        self, mock_cls: MagicMock
    ) -> None:
        mock_cls.return_value.payments.create.return_value = _mollie_create_mock()
        order = _make_pickup_order(self.tenant, self.customer, total="10.00")

        start_qr_for_pickup(
            tenant=self.tenant,
            order_id=order.pk,
            redirect_url="https://kassa.test/betaald/",
            webhook_url="https://kassa.test/webhook/",
            amount=Decimal("3.00"),
        )
        betaling = order.payments.get()
        self.assertEqual(betaling.amount, Decimal("3.00"))
        Payment.objects.filter(pk=betaling.pk).update(status="paid")
        order.refresh_from_db()

        self.assertTrue(finalize_kassa_pickup_after_payment(order))
        order.refresh_from_db()
        self.assertEqual(order.status, "ready_pickup")
        self.assertFalse(order.kassa_settle_on_payment)
        self.assertEqual(qr_sale_state(order), "part_paid")
        # Afbreken blijft kunnen zolang er nog iets openstaat.
        cancel_qr_for_pickup(tenant=self.tenant, order_id=order.pk)

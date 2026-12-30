"""Een toonbankverkoop met pin krijgt de betaalwijze van de aanbieder (CCV_1c)."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch
from uuid import uuid4

from django.core.exceptions import ImproperlyConfigured

from core.test_base import TwoTenantTestCase
from kassa.models import KassaTrustedDevice
from kassa.services.pin_sale import start_pin_sale
from kassa.tests_pin_stekkerdoos import _NepAanbieder
from kassa.tests_services_pin_sale import _CLIENT, _PinFixtureMixin
from orders.models import Order
from payments.terminal_providers import PROVIDERS

_WEBHOOK = "https://kassa.betaalwijze.test/api/payments/webhook/"


class _NepCcv(_NepAanbieder):
    key = "ccv"
    reference_field = "pos_reference"
    order_payment_method = "ccv"
    orphan_may_close_locally = False


class PinBetaalwijzeTests(_PinFixtureMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self._setup_pin_fixtures()
        self.terminal.provider = "ccv"
        self.terminal.save(update_fields=["provider"])
        self.device = KassaTrustedDevice.objects.create(
            tenant=self.tenant,
            user=self.user,
            device_token_hash="hash",
            selected_terminal=self.terminal,
        )

    def _start(self) -> Any:
        return start_pin_sale(
            tenant=self.tenant,
            device=self.device,
            lines=self._lines(2),
            idempotency_key=uuid4(),
            webhook_url=_WEBHOOK,
        )

    def test_pin_op_een_ccv_terminal_maakt_een_bestelling_met_betaalwijze_ccv(self) -> None:
        with patch.dict(PROVIDERS, {"ccv": _NepCcv()}), patch(_CLIENT) as mollie:
            result = self._start()

        mollie.assert_not_called()
        self.assertEqual(result.order.payment_method, "ccv")
        self.assertEqual(result.payment.pos_provider, "ccv")
        self.assertEqual(result.payment.pos_reference, "nep_1")
        self.assertIsNone(result.payment.mollie_payment_id)

    def test_terminal_zonder_stekker_maakt_geen_bestelling(self) -> None:
        self.terminal.provider = "onbekend"
        self.terminal.save(update_fields=["provider"])
        with patch(_CLIENT) as mollie, self.assertRaises(ImproperlyConfigured):
            self._start()

        mollie.assert_not_called()
        self.assertFalse(Order.objects.filter(tenant=self.tenant).exists())

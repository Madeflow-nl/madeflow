"""Tests voor de leesbare Lightning-ontvangstruimte (kassa-kant).

Deze helper draait in het afreken-pad, dus hij mag de node niet bevragen: hij
leest wat de reconcile-cron heeft vastgelegd. Onbekend betekent bewust "geen
oordeel", zodat een ontbrekende meting nooit een betaling blokkeert.
"""

from __future__ import annotations

from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order
from orders.services.counter_bitcoin_payment import RATE_KEY
from payments.models import Payment, TenantPaymentSettings
from pricing.services import bitcoin_inbound_room_eur


class BitcoinInboundRoomEurTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.settings_obj, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)

    def _rate(self, value: str = "55514.1") -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            payment_method="bitcoin",
            order_date=timezone.now(),
            total=Decimal("1.00"),
        )
        Payment.objects.create(
            order=order,
            amount=Decimal("1.00"),
            status="paid",
            method="bitcoin",
            btcpay_invoice_id=f"BTC-RATE-{order.pk}",
            metadata={RATE_KEY: value},
        )

    def _set_sats(self, sats: int | None) -> None:
        self.settings_obj.btcpay_inbound_sats = sats
        self.settings_obj.save(update_fields=["btcpay_inbound_sats"])
        self.tenant.refresh_from_db()

    def test_rekent_sats_om_naar_euro(self) -> None:
        self._set_sats(1_510_546)
        self._rate()

        room = bitcoin_inbound_room_eur(self.tenant)

        assert room is not None
        # 1.510.546 sats bij EUR 55.514 per BTC is ongeveer EUR 838.
        self.assertAlmostEqual(float(room), 838.6, places=0)

    def test_zonder_meting_geen_oordeel(self) -> None:
        self._set_sats(None)
        self._rate()

        self.assertIsNone(bitcoin_inbound_room_eur(self.tenant))

    def test_zonder_koers_geen_oordeel(self) -> None:
        self._set_sats(1_000_000)

        # Nooit een bitcoin-betaling gehad, dus geen koers om mee te rekenen.
        self.assertIsNone(bitcoin_inbound_room_eur(self.tenant))

    def test_koers_nul_geen_oordeel(self) -> None:
        self._set_sats(1_000_000)
        self._rate("0")

        self.assertIsNone(bitcoin_inbound_room_eur(self.tenant))

    def test_onleesbare_koers_geen_oordeel(self) -> None:
        self._set_sats(1_000_000)
        self._rate("geen getal")

        self.assertIsNone(bitcoin_inbound_room_eur(self.tenant))

    def test_leeg_kanaal_is_nul_euro(self) -> None:
        self._set_sats(0)
        self._rate()

        self.assertEqual(bitcoin_inbound_room_eur(self.tenant), Decimal("0"))

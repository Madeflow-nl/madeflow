"""Tests voor de bitcoin-toonbankbetaling-primitive (kassa, Lightning).

Borgt het waarheids-contract van ``start_counter_bitcoin_payment``: een
onbetaalde counter-order + BTCPay-invoice + de Lightning-betaalcode, idempotent
op ``idempotency_key``, en fail-closed bij lege regels, een te hoog vrij bedrag
of een node die niet meewerkt (nooit een afgeronde verkoop zonder echt geld).

Alle HTTP is gemockt (determinisme-guardrail: geen live netwerk).
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.core.exceptions import ImproperlyConfigured
from django.test import override_settings

from core.test_base import MadeFlowTestCase
from orders.models import FreeLinePreset, Order
from orders.services.counter_bitcoin_payment import (
    CounterBitcoinPayment,
    start_counter_bitcoin_payment,
)
from payments.models import Payment, TenantPaymentSettings
from payments.services_btcpay import BtcpayError
from products.models import Product, ProductPrice

_REDIRECT = "https://shop.test/betaald/"
_INVOICE_ID = "BTC-COUNTER-1"
_LINK = "lightning:lnbc18020n1p4g2mlu"
_CREATE = "payments.services_btcpay.BtcpayService.create_invoice"
_LINK_CALL = "payments.services_btcpay.BtcpayService.lightning_payment_details"


@override_settings(ALLOWED_HOSTS=["*"])
class _CounterBitcoinTestBase(MadeFlowTestCase):
    """Tenant met complete BTCPay-koppeling plus een verkoopbaar product."""

    def setUp(self) -> None:
        super().setUp()
        settings_obj, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        settings_obj.btcpay_server_url = "https://btcpay.example.nl"
        settings_obj.btcpay_store_id = "store123"
        settings_obj.btcpay_api_key = "token_abc"
        settings_obj.btcpay_webhook_secret = "whsec_xyz"
        settings_obj.save()
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.00")
        )
        self.preset = FreeLinePreset.objects.create(
            tenant=self.tenant,
            name="Statiegeld",
            vat_category=self.vat_laag,
            ledger_category="8001",
        )

    def _line(self, qty: int = 2) -> list[dict[str, object]]:
        return [{"product_id": self.product.pk, "quantity": qty}]

    def _payment_for(self, order: Order) -> Payment:
        return Payment.objects.create(
            order=order,
            amount=order.total or Decimal("0.00"),
            status="pending",
            method="bitcoin",
            btcpay_invoice_id=_INVOICE_ID,
        )


class StartCounterBitcoinPaymentTests(_CounterBitcoinTestBase):
    """Happy path en het contract eromheen."""

    @patch(_LINK_CALL, return_value=(_LINK, Decimal("55514.1")))
    @patch(_CREATE)
    def test_happy_path_onbetaalde_order_met_lightning_code(
        self, mock_create: MagicMock, mock_link: MagicMock
    ) -> None:
        mock_create.side_effect = lambda order, **_kw: (self._payment_for(order), "url")

        result = start_counter_bitcoin_payment(
            tenant=self.tenant,
            lines=self._line(2),
            idempotency_key=uuid4(),
            redirect_url=_REDIRECT,
        )

        order = result.order
        self.assertIsInstance(result, CounterBitcoinPayment)
        self.assertTrue(result.created)
        self.assertEqual(order.fulfilment_type, "counter")
        self.assertEqual(order.payment_method, "bitcoin")
        # De klant scant deze code; de order is nog NIET betaald.
        self.assertEqual(result.payment_link, _LINK)
        self.assertNotEqual(order.status, "completed")
        self.assertNotEqual(order.status, "paid")
        # Prijs server-side uit de catalogus: 2 x 3.00 + 9% laag-BTW = 6.54.
        self.assertEqual(order.total, Decimal("6.54"))

    @patch(_LINK_CALL, return_value=(_LINK, Decimal("55514.1")))
    @patch(_CREATE)
    def test_betaalcode_bewaard_voor_idempotente_herhaling(
        self, mock_create: MagicMock, mock_link: MagicMock
    ) -> None:
        mock_create.side_effect = lambda order, **_kw: (self._payment_for(order), "url")
        key = uuid4()

        first = start_counter_bitcoin_payment(
            tenant=self.tenant,
            lines=self._line(1),
            idempotency_key=key,
            redirect_url=_REDIRECT,
        )
        second = start_counter_bitcoin_payment(
            tenant=self.tenant,
            lines=self._line(1),
            idempotency_key=key,
            redirect_url=_REDIRECT,
        )

        # Tweede aanroep: zelfde order, zelfde code, geen tweede invoice.
        self.assertTrue(first.created)
        self.assertFalse(second.created)
        self.assertEqual(second.order.pk, first.order.pk)
        self.assertEqual(second.payment_link, _LINK)
        self.assertEqual(mock_create.call_count, 1)
        self.assertEqual(Order.objects.for_tenant(self.tenant).count(), 1)

    @patch("orders.services.receipt.enqueue_receipt", return_value=True)
    @patch(_CREATE)
    def test_nul_euro_order_rondt_af_zonder_node(
        self, mock_create: MagicMock, mock_receipt: MagicMock
    ) -> None:
        free = Product.objects.create(
            tenant=self.tenant, name="Gratis brood", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=free, category=self.price_category, price=Decimal("0.00")
        )

        result = start_counter_bitcoin_payment(
            tenant=self.tenant,
            lines=[{"product_id": free.pk, "quantity": 1}],
            idempotency_key=uuid4(),
            redirect_url=_REDIRECT,
            receipt_email="klant@example.com",
        )

        order = result.order
        order.refresh_from_db()
        self.assertEqual(order.total, Decimal("0.00"))
        self.assertEqual(order.status, "completed")
        self.assertEqual(result.payment_link, "")
        mock_create.assert_not_called()
        mock_receipt.assert_called_once()


class CounterBitcoinFailClosedTests(_CounterBitcoinTestBase):
    """Nooit een verkoop met een halve of onbruikbare betaling."""

    def test_tenant_zonder_koppeling_weigert(self) -> None:
        TenantPaymentSettings.objects.filter(tenant=self.tenant).update(
            btcpay_server_url="", btcpay_store_id="", btcpay_api_key=""
        )

        with self.assertRaises(ImproperlyConfigured):
            start_counter_bitcoin_payment(
                tenant=self.tenant,
                lines=self._line(1),
                idempotency_key=uuid4(),
                redirect_url=_REDIRECT,
            )

    @patch(_CREATE, side_effect=BtcpayError("node plat"))
    def test_node_onbereikbaar_laat_geen_betaling_achter(self, mock_create: MagicMock) -> None:
        with self.assertRaises(BtcpayError):
            start_counter_bitcoin_payment(
                tenant=self.tenant,
                lines=self._line(1),
                idempotency_key=uuid4(),
                redirect_url=_REDIRECT,
            )

        self.assertEqual(Payment.objects.count(), 0)

    @patch(_LINK_CALL, side_effect=BtcpayError("geen lightning"))
    @patch(_CREATE)
    def test_lightning_niet_beschikbaar_faalt_luid(
        self, mock_create: MagicMock, mock_link: MagicMock
    ) -> None:
        mock_create.side_effect = lambda order, **_kw: (self._payment_for(order), "url")

        # Liever een nette fout dan een lege QR op het kassascherm.
        with self.assertRaises(BtcpayError):
            start_counter_bitcoin_payment(
                tenant=self.tenant,
                lines=self._line(1),
                idempotency_key=uuid4(),
                redirect_url=_REDIRECT,
            )

    def test_lege_regels_weigeren(self) -> None:
        with self.assertRaises(ValueError):
            start_counter_bitcoin_payment(
                tenant=self.tenant,
                lines=[],
                idempotency_key=uuid4(),
                redirect_url=_REDIRECT,
            )

    def test_vrij_bedrag_boven_plafond_weigert(self) -> None:
        # Bitcoin is geen achterdeur om het per-tenant plafond heen.
        with self.assertRaises(ValueError):
            start_counter_bitcoin_payment(
                tenant=self.tenant,
                lines=[
                    {
                        "free_amount": Decimal("75.00"),
                        "preset_id": self.preset.pk,
                        "description": "Statiegeld",
                    }
                ],
                idempotency_key=uuid4(),
                redirect_url=_REDIRECT,
                free_amount_cap=Decimal("50.00"),
            )

        self.assertEqual(Order.objects.for_tenant(self.tenant).count(), 0)
        self.assertEqual(Payment.objects.count(), 0)

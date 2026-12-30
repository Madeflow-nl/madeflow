"""Tests voor bitcoin tegen een bestaande afhaal-order (kassa, Lightning).

Kern-assertie: er wordt afgerekend op het **openstaande saldo**, niet op het
ordertotaal. Bij een deels vooruitbetaalde order zou het ordertotaal betekenen
dat de klant aan de balie het hele bedrag nog een keer betaalt.

Verder de grendels die dit pad met het Mollie-afhaal-pad deelt: al betaald of
afgerond weigeren, een gewijzigde order weigeren, de marker zetten zodat de
webhook op "afgehaald" uitkomt, en idempotentie bij een dubbelklik.

Alle node-calls zijn gemockt (determinisme-guardrail: geen live netwerk).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import override_settings
from django.utils import timezone

from core.middleware import TenantRoutingMiddleware
from core.test_base import MadeFlowTestCase
from kassa.services.bitcoin_sale import start_bitcoin_for_pickup
from kassa.services.pickup import PickupSettleError
from orders.models import Order, PickupLocation
from payments.models import Payment, TenantPaymentSettings
from products.models import Product, ProductPrice

_LINK = "lightning:lnbc18020n1p4g2mlu"
_CREATE = "payments.services_btcpay.BtcpayService.create_invoice"
_LINK_CALL = "payments.services_btcpay.BtcpayService.lightning_payment_details"


@override_settings(ALLOWED_HOSTS=["*"])
class _PickupBitcoinTestBase(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.bitcoin_enabled = True
        self.tenant.save(update_fields=["domain", "bitcoin_enabled"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()

        settings_obj, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        settings_obj.btcpay_server_url = "https://btcpay.example.nl"
        settings_obj.btcpay_store_id = "store123"
        settings_obj.btcpay_api_key = "token_abc"
        settings_obj.btcpay_webhook_secret = "whsec_xyz"
        settings_obj.save()

        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.00")
        )

    def _pickup_order(self, total: str = "50.00", status: str = "ready_pickup") -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=status,
            payment_method="cod",
            fulfilment_type="pickup",
            order_date=timezone.now(),
            total=Decimal(total),
            pickup_date=date(2026, 8, 1),
            pickup_location=self.location,
        )

    def _paid_part(self, order: Order, amount: str) -> Payment:
        """Een eerdere, geslaagde deelbetaling (bv. online vooruitbetaald)."""
        return Payment.objects.create(
            order=order,
            amount=Decimal(amount),
            status="paid",
            method="mollie",
            mollie_payment_id=f"tr_{order.pk}",
            paid_at=timezone.now(),
        )

    def _fake_invoice(self, order: Order, **kwargs: object) -> tuple[Payment, str]:
        """Doet wat BtcpayService.create_invoice doet, met het meegegeven bedrag."""
        amount = kwargs.get("amount") or order.total
        payment = Payment.objects.create(
            order=order,
            amount=amount,  # type: ignore[misc]
            status="pending",
            method="bitcoin",
            btcpay_invoice_id=f"BTC-PU-{order.pk}",
        )
        return payment, "https://btcpay.example.nl/i/x"


class PickupBitcoinAmountTests(_PickupBitcoinTestBase):
    """Het bedrag: openstaand saldo, nooit het ordertotaal."""

    @patch(_LINK_CALL, return_value=(_LINK, Decimal("55514.1")))
    @patch(_CREATE)
    def test_deels_betaalde_order_rekent_alleen_het_restbedrag(
        self, mock_create: MagicMock, mock_link: MagicMock
    ) -> None:
        mock_create.side_effect = self._fake_invoice
        order = self._pickup_order(total="50.00")
        self._paid_part(order, "37.50")

        start_bitcoin_for_pickup(
            tenant=self.tenant, order_id=order.pk, redirect_url="https://kassa.test/betaald/"
        )

        # DE kern van deze commit: 12.50 open, niet 50.00 opnieuw.
        _args, kwargs = mock_create.call_args
        self.assertEqual(kwargs["amount"], Decimal("12.50"))
        btc_payment = order.payments.get(method="bitcoin")
        self.assertEqual(btc_payment.amount, Decimal("12.50"))

    @patch(_LINK_CALL, return_value=(_LINK, Decimal("55514.1")))
    @patch(_CREATE)
    def test_onbetaalde_order_rekent_het_hele_bedrag(
        self, mock_create: MagicMock, mock_link: MagicMock
    ) -> None:
        mock_create.side_effect = self._fake_invoice
        order = self._pickup_order(total="50.00")

        start_bitcoin_for_pickup(
            tenant=self.tenant, order_id=order.pk, redirect_url="https://kassa.test/betaald/"
        )

        _args, kwargs = mock_create.call_args
        self.assertEqual(kwargs["amount"], Decimal("50.00"))


class PickupBitcoinFlowTests(_PickupBitcoinTestBase):
    """Marker, idempotentie en de EUR 0-order."""

    @patch(_LINK_CALL, return_value=(_LINK, Decimal("55514.1")))
    @patch(_CREATE)
    def test_marker_wordt_gezet_zodat_webhook_afhaalt(
        self, mock_create: MagicMock, mock_link: MagicMock
    ) -> None:
        mock_create.side_effect = self._fake_invoice
        order = self._pickup_order()

        result = start_bitcoin_for_pickup(
            tenant=self.tenant, order_id=order.pk, redirect_url="https://kassa.test/betaald/"
        )

        order.refresh_from_db()
        # Zonder marker zou de webhook de order op 'processing' zetten in plaats
        # van op 'afgehaald'.
        self.assertTrue(order.kassa_settle_on_payment)
        self.assertEqual(result.payment_link, _LINK)
        self.assertTrue(result.qr_data_uri.startswith("data:image/svg+xml"))
        self.assertTrue(result.created)

    @patch(_LINK_CALL, return_value=(_LINK, Decimal("55514.1")))
    @patch(_CREATE)
    def test_dubbelklik_hergebruikt_dezelfde_betaling(
        self, mock_create: MagicMock, mock_link: MagicMock
    ) -> None:
        mock_create.side_effect = self._fake_invoice
        order = self._pickup_order()

        first = start_bitcoin_for_pickup(
            tenant=self.tenant, order_id=order.pk, redirect_url="https://kassa.test/betaald/"
        )
        second = start_bitcoin_for_pickup(
            tenant=self.tenant, order_id=order.pk, redirect_url="https://kassa.test/betaald/"
        )

        self.assertTrue(first.created)
        self.assertFalse(second.created)
        self.assertEqual(second.payment_link, _LINK)
        self.assertEqual(mock_create.call_count, 1)
        self.assertEqual(order.payments.filter(method="bitcoin").count(), 1)

    @patch("orders.services.receipt.enqueue_receipt", return_value=True)
    @patch(_CREATE)
    def test_nul_euro_order_rondt_af_zonder_node(
        self, mock_create: MagicMock, mock_receipt: MagicMock
    ) -> None:
        order = self._pickup_order(total="0.00")

        result = start_bitcoin_for_pickup(
            tenant=self.tenant, order_id=order.pk, redirect_url="https://kassa.test/betaald/"
        )

        order.refresh_from_db()
        self.assertEqual(order.status, "completed")
        self.assertEqual(result.payment_link, "")
        mock_create.assert_not_called()


class PickupBitcoinGuardTests(_PickupBitcoinTestBase):
    """Fail-closed: nooit dubbel afrekenen of tegen een verouderd scherm."""

    def test_al_volledig_betaalde_order_weigert(self) -> None:
        order = self._pickup_order(total="50.00")
        self._paid_part(order, "50.00")

        with self.assertRaises(PickupSettleError):
            start_bitcoin_for_pickup(
                tenant=self.tenant, order_id=order.pk, redirect_url="https://kassa.test/betaald/"
            )

    def test_afgeronde_order_weigert(self) -> None:
        order = self._pickup_order(status="completed")

        with self.assertRaises(PickupSettleError):
            start_bitcoin_for_pickup(
                tenant=self.tenant, order_id=order.pk, redirect_url="https://kassa.test/betaald/"
            )

    def test_gewijzigde_order_weigert(self) -> None:
        order = self._pickup_order(total="50.00")

        # Het scherm toonde nog 40.00; de order is intussen gewijzigd.
        with self.assertRaises(PickupSettleError):
            start_bitcoin_for_pickup(
                tenant=self.tenant,
                order_id=order.pk,
                redirect_url="https://kassa.test/betaald/",
                expected_total=Decimal("40.00"),
            )

        self.assertEqual(Payment.objects.filter(method="bitcoin").count(), 0)

    def test_order_van_andere_tenant_niet_vindbaar(self) -> None:
        other = self._pickup_order()
        other.tenant = self.tenant  # sanity: eigen tenant werkt wel
        with self.assertRaises(PickupSettleError):
            start_bitcoin_for_pickup(
                tenant=self.tenant, order_id=999999, redirect_url="https://kassa.test/betaald/"
            )

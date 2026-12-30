"""Tests voor de kassa-wrapper rond de bitcoin-toonbankbetaling.

De wrapper voegt één ding toe aan de gedeelde primitive: de QR-data-URI voor het
medewerker-scherm. Plus het per-tenant plafond voor een vrij bedrag, dat hier
opgehaald en doorgegeven wordt. Die twee dingen borgt dit bestand; het contract
van de primitive zelf staat in
``orders/tests_services_counter_bitcoin_payment.py``.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.test import override_settings

from core.test_base import MadeFlowTestCase
from kassa.models import KassaSettings
from kassa.services.bitcoin_sale import start_bitcoin_sale
from orders.models import FreeLinePreset, Order
from payments.models import Payment, TenantPaymentSettings
from products.models import Product, ProductPrice

_LINK = "lightning:lnbc18020n1p4g2mlu"
_CREATE = "payments.services_btcpay.BtcpayService.create_invoice"
_LINK_CALL = "payments.services_btcpay.BtcpayService.lightning_payment_details"


@override_settings(ALLOWED_HOSTS=["*"])
class StartBitcoinSaleTests(MadeFlowTestCase):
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

    def _payment_for(self, order: Order) -> Payment:
        return Payment.objects.create(
            order=order,
            amount=order.total or Decimal("0.00"),
            status="pending",
            method="bitcoin",
            btcpay_invoice_id=f"BTC-{order.pk}",
        )

    @patch(_LINK_CALL, return_value=(_LINK, Decimal("55514.1")))
    @patch(_CREATE)
    def test_qr_data_uri_wordt_toegevoegd(
        self, mock_create: MagicMock, mock_link: MagicMock
    ) -> None:
        mock_create.side_effect = lambda order, **_kw: (self._payment_for(order), "url")

        result = start_bitcoin_sale(
            tenant=self.tenant,
            lines=[{"product_id": self.product.pk, "quantity": 1}],
            idempotency_key=uuid4(),
            redirect_url="https://kassa.test/betaald/",
        )

        # De QR is het enige dat deze laag toevoegt; de code komt uit de primitive.
        self.assertEqual(result.payment_link, _LINK)
        self.assertTrue(result.qr_data_uri.startswith("data:image/svg+xml"))
        self.assertTrue(result.created)

    @patch(_CREATE)
    def test_nul_euro_order_geeft_geen_qr(self, mock_create: MagicMock) -> None:
        free = Product.objects.create(
            tenant=self.tenant, name="Gratis brood", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=free, category=self.price_category, price=Decimal("0.00")
        )

        result = start_bitcoin_sale(
            tenant=self.tenant,
            lines=[{"product_id": free.pk, "quantity": 1}],
            idempotency_key=uuid4(),
            redirect_url="https://kassa.test/betaald/",
        )

        # Niets te scannen: de verkoop is al afgerond.
        self.assertEqual(result.payment_link, "")
        self.assertEqual(result.qr_data_uri, "")
        mock_create.assert_not_called()

    def test_vrij_bedrag_boven_tenant_plafond_weigert(self) -> None:
        KassaSettings.objects.update_or_create(
            tenant=self.tenant, defaults={"max_free_amount": Decimal("50.00")}
        )
        preset = FreeLinePreset.objects.create(
            tenant=self.tenant,
            name="Statiegeld",
            vat_category=self.vat_laag,
            ledger_category="8001",
        )

        # De wrapper haalt het plafond op; bitcoin mag er niet omheen.
        with self.assertRaises(ValueError):
            start_bitcoin_sale(
                tenant=self.tenant,
                lines=[
                    {
                        "free_amount": Decimal("75.00"),
                        "preset_id": preset.pk,
                        "description": "Statiegeld",
                    }
                ],
                idempotency_key=uuid4(),
                redirect_url="https://kassa.test/betaald/",
            )

        self.assertEqual(Order.objects.for_tenant(self.tenant).count(), 0)

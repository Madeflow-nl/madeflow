"""Tests voor de gedeelde counter-QR-betaling-primitive (COMMIT_2).

Borgt het waarheids-contract van ``start_counter_qr_payment``: een onbetaalde
counter-order + Mollie-payment + checkout_url, idempotent op ``idempotency_key``,
en fail-closed bij lege regels / ontbrekende Mollie-config (nooit een betaalde of
afgeronde verkoop zonder echt geld). De kassa-wrapper hangt hier alleen een
QR-data-URI omheen; die gedragsneutraliteit borgt ``kassa/tests_qr.py``.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.core.exceptions import ImproperlyConfigured
from django.test import override_settings

from core.test_base import MadeFlowTestCase
from orders.models import FreeLinePreset, Order
from orders.services.counter_qr_payment import CounterQrPayment, start_counter_qr_payment
from payments.models import Payment
from products.models import Product, ProductPrice

_MOLLIE_ID = "tr_counter_qr_1"
_REDIRECT = "https://shop.test/betaald/"
_WEBHOOK = "https://shop.test/api/payments/webhook/"


def _mollie_create_mock() -> MagicMock:
    m = MagicMock()
    m.id = _MOLLIE_ID
    m.checkout_url = "https://checkout.mollie.test/abc"
    return m


@override_settings(MOLLIE_API_KEY="test_mock_key", ALLOWED_HOSTS=["*"])
class StartCounterQrPaymentTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_mock_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.00")
        )

    def _line(self, qty: int = 2) -> list[dict[str, object]]:
        return [{"product_id": self.product.pk, "quantity": qty}]

    def _mock(self, mock_cls: MagicMock) -> MagicMock:
        client = MagicMock()
        client.payments.create.return_value = _mollie_create_mock()
        mock_cls.return_value = client
        return client

    @patch("payments.services.MollieClient")
    def test_happy_path_counter_order_payment_checkout_url(self, mock_cls: MagicMock) -> None:
        self._mock(mock_cls)
        result = start_counter_qr_payment(
            tenant=self.tenant,
            lines=self._line(2),
            idempotency_key=uuid4(),
            redirect_url=_REDIRECT,
            webhook_url=_WEBHOOK,
        )
        order = result.order
        self.assertIsInstance(result, CounterQrPayment)
        self.assertTrue(result.created)
        self.assertEqual(order.fulfilment_type, "counter")
        self.assertEqual(order.payment_method, "mollie")
        self.assertNotEqual(order.status, "completed")  # nog niet betaald
        self.assertIn("checkout.mollie.test", result.checkout_url)
        self.assertEqual(order.payments.filter(mollie_payment_id=_MOLLIE_ID).count(), 1)
        # Prijs server-side uit de catalogus: 2 x 3.00 + 9% laag-BTW = 6.54.
        self.assertEqual(order.total, Decimal("6.54"))

    @patch("orders.services.receipt.enqueue_receipt", return_value=True)
    @patch("payments.services.MollieClient")
    def test_zero_amount_counter_completes_with_receipt_no_mollie(
        self, mock_cls: MagicMock, mock_receipt: MagicMock
    ) -> None:
        """EUR 0-toonbankorder: completed + bon, geen Mollie-call, geen Payment-rij."""
        client = self._mock(mock_cls)
        free = Product.objects.create(
            tenant=self.tenant, name="Gratis brood", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=free, category=self.price_category, price=Decimal("0.00")
        )

        result = start_counter_qr_payment(
            tenant=self.tenant,
            lines=[{"product_id": free.pk, "quantity": 1}],
            idempotency_key=uuid4(),
            redirect_url=_REDIRECT,
            webhook_url=_WEBHOOK,
            receipt_email="klant@example.com",
        )

        order = result.order
        order.refresh_from_db()
        self.assertEqual(order.total, Decimal("0.00"))
        self.assertEqual(order.status, "completed")
        client.payments.create.assert_not_called()
        mock_receipt.assert_called_once()
        self.assertEqual(order.payments.count(), 0)
        # checkout_url wijst naar de bedankpagina (tracking_token), niet Mollie.
        self.assertIn(str(order.tracking_token), result.checkout_url)

    @patch("payments.services.MollieClient")
    def test_redirect_url_krijgt_tracking_token(self, mock_cls: MagicMock) -> None:
        """Mollie krijgt /betaald/<token>/ als redirect, niet de kale basis."""
        client = self._mock(mock_cls)
        result = start_counter_qr_payment(
            tenant=self.tenant,
            lines=self._line(1),
            idempotency_key=uuid4(),
            redirect_url=_REDIRECT,
            webhook_url=_WEBHOOK,
        )
        payload = client.payments.create.call_args[0][0]
        self.assertEqual(payload["redirectUrl"], f"{_REDIRECT}{result.order.tracking_token}/")

    @patch("payments.services.MollieClient")
    def test_idempotent_zelfde_key_geen_tweede_order_of_mollie_call(
        self, mock_cls: MagicMock
    ) -> None:
        client = self._mock(mock_cls)
        key = uuid4()
        first = start_counter_qr_payment(
            tenant=self.tenant,
            lines=self._line(1),
            idempotency_key=key,
            redirect_url=_REDIRECT,
            webhook_url=_WEBHOOK,
        )
        second = start_counter_qr_payment(
            tenant=self.tenant,
            lines=self._line(1),
            idempotency_key=key,
            redirect_url=_REDIRECT,
            webhook_url=_WEBHOOK,
        )
        self.assertTrue(first.created)
        self.assertFalse(second.created)
        self.assertEqual(first.order.pk, second.order.pk)
        self.assertEqual(client.payments.create.call_count, 1)
        # De idempotente tak hergebruikt de checkout_url uit de payment-metadata.
        self.assertEqual(second.checkout_url, first.checkout_url)
        self.assertEqual(Order.objects.for_tenant(self.tenant).count(), 1)

    @patch("payments.services.MollieClient")
    def test_lege_regels_geweigerd_geen_order_geen_mollie_call(self, mock_cls: MagicMock) -> None:
        client = self._mock(mock_cls)
        with self.assertRaises(ValueError):
            start_counter_qr_payment(
                tenant=self.tenant,
                lines=[],
                idempotency_key=uuid4(),
                redirect_url=_REDIRECT,
                webhook_url=_WEBHOOK,
            )
        self.assertEqual(Order.objects.for_tenant(self.tenant).count(), 0)
        client.payments.create.assert_not_called()


@override_settings(MOLLIE_API_KEY="test_mock_key", ALLOWED_HOSTS=["*"])
class StartCounterQrPaymentFreeLineTests(MadeFlowTestCase):
    """Regressie 25 juli 2026: een vrij bedrag in het mandje brak de QR-betaling.

    De kassa-buitendeur laat een vrije regel toe, maar deze primitive greep
    rechtstreeks naar ``line["product_id"]`` en gooide een ``KeyError`` -> 502 in
    de kassa ("netwerkfout"), geen enkele QR-betaling mogelijk met los bedrag.
    """

    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_mock_key"
        self.tenant.save(update_fields=["mollie_api_key"])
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

    def _mock(self, mock_cls: MagicMock) -> MagicMock:
        client = MagicMock()
        client.payments.create.return_value = _mollie_create_mock()
        mock_cls.return_value = client
        return client

    @patch("payments.services.MollieClient")
    def test_vrije_regel_levert_order_met_betaling(self, mock_cls: MagicMock) -> None:
        """Een los bedrag van EUR 2,50 wordt gewoon een QR-order met Mollie-payment."""
        self._mock(mock_cls)

        result = start_counter_qr_payment(
            tenant=self.tenant,
            lines=[
                {
                    "free_amount": Decimal("2.50"),
                    "preset_id": self.preset.pk,
                    "description": "Statiegeld",
                }
            ],
            idempotency_key=uuid4(),
            redirect_url=_REDIRECT,
            webhook_url=_WEBHOOK,
        )

        line = result.order.lines.get()
        self.assertIsNone(line.product)
        self.assertEqual(line.line_description, "Statiegeld")
        self.assertEqual(result.order.total_incl_vat, Decimal("2.50"))
        self.assertIn("checkout.mollie.test", result.checkout_url)

    @patch("payments.services.MollieClient")
    def test_product_en_vrije_regel_samen_in_een_mandje(self, mock_cls: MagicMock) -> None:
        """Het echte kassa-mandje: een broodje plus statiegeld in één QR-betaling."""
        self._mock(mock_cls)

        result = start_counter_qr_payment(
            tenant=self.tenant,
            lines=[
                {"product_id": self.product.pk, "quantity": 1},
                {
                    "free_amount": Decimal("2.50"),
                    "preset_id": self.preset.pk,
                    "description": "Statiegeld",
                },
            ],
            idempotency_key=uuid4(),
            redirect_url=_REDIRECT,
            webhook_url=_WEBHOOK,
        )

        self.assertEqual(result.order.lines.count(), 2)
        # 1 x 3.00 + 9% = 3.27, plus 2.50 vrij bedrag incl = 5.77.
        self.assertEqual(result.order.total_incl_vat, Decimal("5.77"))

    @patch("payments.services.MollieClient")
    def test_bedrag_boven_plafond_geweigerd_geen_order_geen_mollie_call(
        self, mock_cls: MagicMock
    ) -> None:
        """QR is geen achterdeur om het vrij-bedrag-plafond te omzeilen."""
        client = self._mock(mock_cls)

        with self.assertRaises(ValueError):
            start_counter_qr_payment(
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
                webhook_url=_WEBHOOK,
                free_amount_cap=Decimal("50.00"),
            )

        self.assertEqual(Order.objects.for_tenant(self.tenant).count(), 0)
        client.payments.create.assert_not_called()


@override_settings(MOLLIE_API_KEY="", ALLOWED_HOSTS=["*"])
class StartCounterQrPaymentFailClosedTests(MadeFlowTestCase):
    """Ontbrekende Mollie-config -> nooit een betaalde of afgeronde verkoop."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = ""
        self.tenant.save(update_fields=["mollie_api_key"])
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.00")
        )

    def test_ontbrekende_mollie_config_stopt_fail_closed(self) -> None:
        with self.assertRaises(ImproperlyConfigured):
            start_counter_qr_payment(
                tenant=self.tenant,
                lines=[{"product_id": self.product.pk, "quantity": 1}],
                idempotency_key=uuid4(),
                redirect_url=_REDIRECT,
                webhook_url=_WEBHOOK,
            )
        # Geen betaling, geen afgeronde verkoop: nooit geld zonder Mollie.
        self.assertFalse(Payment.objects.filter(order__tenant=self.tenant).exists())
        self.assertFalse(Order.objects.for_tenant(self.tenant).filter(status="completed").exists())

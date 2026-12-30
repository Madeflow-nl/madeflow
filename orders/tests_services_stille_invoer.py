"""Stille invoer: een bestelling boeken zonder de klant te mailen.

Bedoeld voor een levering die al geweest is en alleen nog administratief in het
systeem moet staan (meestal om er een factuur van te maken). De balie zet het
vinkje; de bevestigingsmail blijft achterwege, de rest van de flow niet.

Twee lagen, conform ADR-0002: de buitendeur (`OrderCreateForm`) en de service
(`create_order` -> `finalize_order_status`).
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.forms import OrderCreateForm
from orders.models import Order, OrderCreatedVia, PickupLocation
from orders.services.order_create import OrderLineInput, create_order
from orders.services.order_creation_flow import finalize_order_status
from products.models import Product, ProductPrice


class OrderCreateFormStilleInvoerTests(MadeFlowTestCase):
    """De buitendeur: het vinkje is opt-in en fail-safe."""

    def _data(self, **extra: str) -> dict[str, str]:
        data = {
            "fulfilment_type": "counter",
            "customer_type": "existing",
            "order_lines_json": json.dumps([{"product_id": 1, "quantity": 1}]),
            "payment_method": "cod",
        }
        data.update(extra)
        return data

    def test_veld_afwezig_betekent_wel_mailen(self) -> None:
        form = OrderCreateForm(self._data(), tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertFalse(form.cleaned_data["suppress_confirmation_email"])

    def test_aangevinkt_betekent_niet_mailen(self) -> None:
        form = OrderCreateForm(self._data(suppress_confirmation_email="1"), tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertTrue(form.cleaned_data["suppress_confirmation_email"])


class CreateOrderStilleInvoerTests(FrozenTimeMixin, MadeFlowTestCase):
    """De service: `notify_customer=False` houdt alleen de mail tegen."""

    def setUp(self) -> None:
        super().setUp()
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["email"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Zuurdesem",
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.product,
            category=self.price_category,
            price=Decimal("4.50"),
            is_available=True,
        )
        self.pickup_date: date = self.FIXED_NOW.date() + timedelta(days=3)

    def _create(self, **extra: object) -> object:
        order, _token = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=self.product.id, quantity=2)],
            fulfilment_type="pickup",
            payment_method="cod",
            tenant=self.tenant,
            price_category_slug=self.price_category.slug,
            pickup_date=self.pickup_date,
            pickup_location=self.location,
            created_via=OrderCreatedVia.STAFF_BACKOFFICE,
            **extra,  # type: ignore[arg-type]
        )
        return order

    @patch("orders.services.order_status.OrderStatusService._send_processing_emails")
    def test_default_stuurt_de_bevestiging(self, mock_send: MagicMock) -> None:
        self._create()
        mock_send.assert_called_once()

    @patch("orders.services.order_status.OrderStatusService._send_processing_emails")
    def test_stille_invoer_stuurt_geen_bevestiging(self, mock_send: MagicMock) -> None:
        self._create(notify_customer=False)
        mock_send.assert_not_called()

    @patch("orders.services.order_status.OrderStatusService._send_processing_emails")
    def test_stille_invoer_laat_de_rest_van_de_flow_staan(self, mock_send: MagicMock) -> None:
        """Alleen de mail valt weg: status, regels en totaal blijven normaal."""
        order = self._create(notify_customer=False)
        order.refresh_from_db()  # type: ignore[attr-defined]
        self.assertEqual(order.status, "processing")  # type: ignore[attr-defined]
        self.assertEqual(order.lines.count(), 1)  # type: ignore[attr-defined]
        # Totaal is berekend (exacte btw-stand hoort bij de prijs-tests).
        self.assertGreater(order.total, Decimal("0.00"))  # type: ignore[attr-defined]
        self.assertIsNone(order.confirmation_email_sent_at)  # type: ignore[attr-defined]
        mock_send.assert_not_called()


class FinalizeOrderStatusStilleInvoerTests(FrozenTimeMixin, MadeFlowTestCase):
    """De doorgeeflaag: de wens van de balie bereikt de transitie ongeschonden."""

    def setUp(self) -> None:
        super().setUp()
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            order_date=timezone.now(),
            total=Decimal("12.00"),
        )

    @patch("orders.services.order_status.OrderStatusService.transition")
    def test_default_laat_de_mail_staan(self, mock_transition: MagicMock) -> None:
        finalize_order_status(self.order, "cod")
        self.assertTrue(mock_transition.call_args.kwargs["notify_customer"])

    @patch("orders.services.order_status.OrderStatusService.transition")
    def test_stille_wens_reist_mee(self, mock_transition: MagicMock) -> None:
        finalize_order_status(self.order, "cod", notify_customer=False)
        self.assertFalse(mock_transition.call_args.kwargs["notify_customer"])

    @patch("orders.services.order_status.OrderStatusService.transition")
    def test_mollie_blijft_een_no_op(self, mock_transition: MagicMock) -> None:
        """Mollie wacht op de webhook: geen transitie, ook niet met de vlag."""
        finalize_order_status(self.order, "mollie", notify_customer=False)
        mock_transition.assert_not_called()

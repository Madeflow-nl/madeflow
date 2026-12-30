"""Schema- en callsite-tests voor ``created_via`` + ``OrderCreatedVia``.

COMMIT_1 (PLAN_ORDER_MAIL_FIX): schema-velden, choices-waarden, regression
op output-serializer.

COMMIT_2 (PLAN_ORDER_MAIL_FIX): service-pass-through en callsite-source-checks
op de vier productie-entrypoints (webshop API, backoffice-create-view,
Mollie-test-view, recurring cron).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from django.conf import settings
from django.utils import timezone

from api.serializers.webshop_order import OrderStatusSerializer
from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderCreatedVia, PickupLocation
from orders.services.order_create import OrderLineInput, create_order
from products.models import Product, ProductPrice


class OrderCreatedViaFieldTests(MadeFlowTestCase):
    """Smoke- en regression-tests voor created_via op Order."""

    def _make_order(self, **kwargs: object) -> Order:
        defaults: dict[str, object] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "pending",
            "payment_method": "cod",
            "order_date": timezone.now(),
            "total": Decimal("10.00"),
            "total_tax": Decimal("0.90"),
            "pickup_date": date.today(),
        }
        defaults.update(kwargs)
        return Order.objects.create(**defaults)

    def test_default_created_via_is_empty_string(self) -> None:
        order = self._make_order()
        self.assertEqual(order.created_via, "")

    def test_text_choices_values(self) -> None:
        self.assertEqual(OrderCreatedVia.WEBSHOP.value, "webshop")
        self.assertEqual(OrderCreatedVia.STAFF_BACKOFFICE.value, "staff_backoffice")
        self.assertEqual(OrderCreatedVia.RECURRING_CRON.value, "recurring_cron")

    def test_order_status_serializer_does_not_expose_created_via(self) -> None:
        # OrderStatusSerializer is de enige output-serializer voor Order
        # (publieke status-endpoint). created_via is intern en mag niet lekken.
        order = self._make_order(created_via=OrderCreatedVia.WEBSHOP)
        data = OrderStatusSerializer(order).data
        self.assertNotIn("created_via", data)


class CreateOrderServicePassThroughTests(MadeFlowTestCase):
    """create_order() geeft de meegegeven created_via 1-op-1 door aan Order."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR-CV-001",
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.product,
            category=self.price_category,
            price=Decimal("5.00"),
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel",
            type="shop",
            is_active=True,
        )

    def _call_create_order(self, **kwargs: Any) -> Order:
        defaults: dict[str, Any] = {
            "customer": self.customer,
            "lines": [OrderLineInput(product_id=self.product.pk, quantity=1)],
            "fulfilment_type": "pickup",
            "payment_method": "cod",
            "tenant": self.tenant,
            "pickup_date": date(2026, 6, 1),
            "pickup_location": self.location,
        }
        defaults.update(kwargs)
        order, _token = create_order(**defaults)
        return order

    def test_webshop_constant_persists(self) -> None:
        order = self._call_create_order(created_via=OrderCreatedVia.WEBSHOP)
        self.assertEqual(order.created_via, "webshop")

    def test_staff_backoffice_constant_persists(self) -> None:
        order = self._call_create_order(created_via=OrderCreatedVia.STAFF_BACKOFFICE)
        self.assertEqual(order.created_via, "staff_backoffice")

    def test_recurring_cron_constant_persists(self) -> None:
        order = self._call_create_order(created_via=OrderCreatedVia.RECURRING_CRON)
        self.assertEqual(order.created_via, "recurring_cron")

    def test_default_param_yields_empty_string(self) -> None:
        order = self._call_create_order()
        self.assertEqual(order.created_via, "")


class CallsiteSourceCheckTests(MadeFlowTestCase):
    """Statische source-checks: vier productie-callsites zetten de juiste constant.

    Verifieert per file dat ``created_via=OrderCreatedVia.<VALUE>`` letterlijk
    in de source voorkomt. Niet ideaal (kwetsbaar voor formatting), maar de
    enige regression-guard tegen "callsite vergeet de constant toe te voegen"
    zonder voor elk van de vier paden een volledige view-stack op te tuigen.
    Service-pass-through wordt door ``CreateOrderServicePassThroughTests``
    gedekt; view-stack-breuken worden door de bredere regressie-suite gevangen.
    """

    def _read_source(self, relative_path: str) -> str:
        return (Path(settings.BASE_DIR) / relative_path).read_text()

    def test_backoffice_create_view_uses_staff_backoffice(self) -> None:
        text = self._read_source("orders/views/order_create.py")
        self.assertIn("created_via=OrderCreatedVia.STAFF_BACKOFFICE", text)

    def test_webshop_api_uses_webshop(self) -> None:
        # De webshop-callsite verhuisde bij de gelaagd-refactor van de view naar
        # de service (place_webshop_order); de guard volgt de create_order-aanroep.
        text = self._read_source("orders/services/webshop_checkout.py")
        self.assertIn("created_via=OrderCreatedVia.WEBSHOP", text)

    def test_payment_test_view_uses_webshop(self) -> None:
        # payment_test_view is geen echte productie-callsite (Mollie sandbox-
        # test-view voor staff), maar krijgt WEBSHOP zodat het simulatie-pad
        # consistent is met de echte webshop-Mollie-flow.
        text = self._read_source("payments/views.py")
        self.assertIn("created_via=OrderCreatedVia.WEBSHOP", text)

    def test_recurring_generate_uses_recurring_cron(self) -> None:
        # De create_order-argumenten van de cron staan sinds 3 dec 2026 in levering_maken.
        text = self._read_source("recurring_orders/services/levering_maken.py")
        self.assertIn("created_via=OrderCreatedVia.RECURRING_CRON", text)

    def test_kassa_checkout_uses_kassa(self) -> None:
        text = self._read_source("kassa/services/checkout.py")
        self.assertIn("created_via=OrderCreatedVia.KASSA", text)

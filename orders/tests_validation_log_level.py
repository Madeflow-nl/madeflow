"""Tests dat gevangen business-validaties op WARNING loggen, niet ERROR.

Achtergrond: `logger.error` op een verwachte 400 stuurt ruis naar Sentry
(LoggingIntegration pakt ERROR-level op). De backoffice-edit-views in
`orders.views.order_api` loggen die gevangen `ValueError`-validaties daarom op
WARNING. Het 400-gedrag voor de gebruiker blijft onveranderd; alleen het
log-niveau (en daarmee Sentry-zichtbaarheid) wijzigt.

Zie `docs/features/sentry-ruis-filter.md` (COMMIT_3).
"""

from __future__ import annotations

import json
import logging
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.urls import reverse
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Invoice, Order, OrderLine, PickupLocation
from orders.tests_order_create_view import OrderCreateViewTestBase
from products.models import Product, ProductPrice

_LOGGER = "orders.views.order_api"
_CREATE_LOGGER = "orders.views.order_create"


class ValidationLogLevelTests(MadeFlowTestCase):
    """Verwachte 400's loggen op WARNING, niet ERROR (geen Sentry-ruis)."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", is_active=True
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR001",
            is_active=True,
            vat_category=self.vat_laag,
            daily_capacity=100,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.50")
        )

    def _completed_on_account_order_with_invoice(self) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            payment_method="on_account",
            order_date=timezone.now(),
            pickup_date=timezone.localdate() - timedelta(days=1),
            pickup_location=self.location,
            total=Decimal("3.50"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("3.21"),
            total_price=Decimal("3.21"),
            total_tax=Decimal("0.29"),
            tax_rate=Decimal("0.0900"),
        )
        order.invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-9300",
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=14),
            total_excl_vat=Decimal("3.21"),
            total_vat=Decimal("0.29"),
            total_incl_vat=Decimal("3.50"),
        )
        order.save(update_fields=["invoice"])
        return order

    def _editable_order(self) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            order_date=timezone.now(),
            pickup_date=timezone.localdate() + timedelta(days=7),
            pickup_location=self.location,
            total=Decimal("3.50"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("3.50"),
            total_price=Decimal("3.50"),
            total_tax=Decimal("0.29"),
            tax_rate=Decimal("0.0900"),
        )
        return order

    def _assert_warning_not_error(self, records: list[logging.LogRecord]) -> None:
        """Bevestig: gelogd op WARNING, geen ENKELE ERROR (anders Sentry-ruis)."""
        self.assertTrue(
            any(r.levelname == "WARNING" for r in records),
            "verwachtte een WARNING-log voor de gevangen validatie",
        )
        self.assertFalse(
            any(r.levelname == "ERROR" for r in records),
            "validatie-400 mag niet op ERROR loggen (zou Sentry-ruis zijn)",
        )

    def test_update_lines_validation_logs_warning_not_error(self) -> None:
        """Bewerken van completed on_account-order met factuur: 400 op WARNING."""
        order = self._completed_on_account_order_with_invoice()
        url = reverse("orders:api_update_lines", args=[order.id])
        line = order.lines.first()
        assert line is not None
        payload = {"updates": [{"line_id": line.id, "quantity": 2, "price": 3.50}]}
        with self.assertLogs(_LOGGER, level="WARNING") as cm:
            response = self.client.post(
                url, data=json.dumps(payload), content_type="application/json"
            )
        self.assertEqual(response.status_code, 400, response.content)
        self._assert_warning_not_error(cm.records)

    def test_add_line_over_capacity_logs_warning_not_error(self) -> None:
        """Toevoegen boven dag-capaciteit: 400 op WARNING, niet ERROR."""
        self.product.daily_capacity = 1
        self.product.save(update_fields=["daily_capacity"])
        order = self._editable_order()
        url = reverse("orders:api_add_line", args=[order.id])
        payload = {"product_id": self.product.id, "quantity": 999}
        with self.assertLogs(_LOGGER, level="WARNING") as cm:
            response = self.client.post(
                url, data=json.dumps(payload), content_type="application/json"
            )
        self.assertEqual(response.status_code, 400, response.content)
        self._assert_warning_not_error(cm.records)


class OrderCreateValidationLogLevelTests(OrderCreateViewTestBase):
    """De gevangen `ValueError` in de bestel-aanmaak-view logt op WARNING.

    Hergebruikt de view-test-base (POS-setup + `_valid_post_data`). Sinds het
    formulier ongeldige aantallen aan de buitendeur weigert, bereikt geen
    formulierinvoer meer de service-ValueError; daarom gooit de service hier
    geforceerd een plain `ValueError`, die de view afvangt en als nette
    foutmelding rendert.
    """

    def test_order_create_value_error_logs_warning_not_error(self) -> None:
        self._login()
        data = self._valid_post_data(
            order_lines_json=json.dumps([{"product_id": self.product.pk, "quantity": 1}])
        )
        with (
            patch(
                "orders.views.order_create.create_order_with_capacity_override",
                side_effect=ValueError("servicevangnet weigert regel"),
            ),
            self.assertLogs(_CREATE_LOGGER, level="WARNING") as cm,
        ):
            response = self.client.post(reverse("orders:create"), data)
        # Form opnieuw gerenderd met foutmelding (geen 302-redirect), gedrag onveranderd.
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(
            any(r.levelname == "WARNING" for r in cm.records),
            "verwachtte een WARNING-log voor de gevangen ValueError",
        )
        self.assertFalse(
            any(r.levelname == "ERROR" for r in cm.records),
            "ValueError in order_create mag niet op ERROR loggen (Sentry-ruis)",
        )

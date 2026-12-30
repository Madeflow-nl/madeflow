"""View-tests voor het cashier-edit-endpoint (COMMIT_3).

Het ``pickup_edit_lines``-endpoint: rol-gate (cashier, niet IsOrderOwner),
buitendeur-validatie en de happy path. De balie is cutoff-vrij
(``can_edit_lines``): een vandaag-afhalen-order is bewerkbaar. De service-laag +
tenant-isolatie staan in ``kassa/tests_services_afhaal_edit.py``.
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any
from uuid import uuid4

from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.utils import timezone

from core.middleware import TenantRoutingMiddleware
from core.models import TenantStaff
from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine
from payments.models import Payment, Refund
from products.models import Product


def _pickup_order(tenant: Any, customer: Any, *, status: str = "ready_pickup") -> Order:
    return Order.objects.create(
        tenant=tenant,
        customer=customer,
        status=status,
        order_date=timezone.now(),
        pickup_date=timezone.localdate(),
        fulfilment_type="pickup",
        payment_method="cod",
        total=Decimal("0.00"),
    )


def _line(order: Order, product: Product, *, quantity: int, unit_price_incl: str) -> OrderLine:
    incl = Decimal(unit_price_incl)
    return OrderLine.objects.create(
        order=order,
        product=product,
        quantity=quantity,
        unit_price=incl,
        unit_price_incl=incl,
        total_price=incl * quantity,
        total_tax=Decimal("0.00"),
        tax_rate=Decimal("0.09"),
    )


@override_settings(ALLOWED_HOSTS=["*"])
class PickupEditViewTests(MadeFlowTestCase):
    """Het cashier-gated endpoint: rol-gate, buitendeur-validatie, happy path."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()

        self.cashier = User.objects.create_user(username="kassa1", password="pw")  # noqa: S106
        TenantStaff.objects.create(
            user=self.cashier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )
        self.cashier_client = Client()
        self.cashier_client.login(username="kassa1", password="pw")

        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )
        self.order = _pickup_order(self.tenant, self.customer)
        self.line = _line(self.order, self.product, quantity=2, unit_price_incl="3.00")

    def _post(self, client: Client, payload: dict[str, Any]) -> Any:
        return client.post(
            "/api/pickup/edit-lines/",
            data=json.dumps(payload),
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )

    def test_cashier_lowers_quantity_cutoff_exempt(self) -> None:
        # Vandaag-afhalen-order (over de klant-cutoff) is aan de balie bewerkbaar.
        resp = self._post(
            self.cashier_client,
            {"order_id": self.order.id, "lines": [{"line_id": self.line.id, "quantity": 1}]},
        )
        self.assertEqual(resp.status_code, 200)
        self.line.refresh_from_db()
        self.assertEqual(self.line.quantity, 1)
        self.assertEqual(len(resp.json()["lines"]), 1)

    def test_empty_lines_returns_400(self) -> None:
        resp = self._post(self.cashier_client, {"order_id": self.order.id, "lines": []})
        self.assertEqual(resp.status_code, 400)
        self.line.refresh_from_db()
        self.assertEqual(self.line.quantity, 2)

    def test_non_editable_order_returns_400(self) -> None:
        self.order.status = "cancelled"
        self.order.save(update_fields=["status"])
        resp = self._post(
            self.cashier_client,
            {"order_id": self.order.id, "lines": [{"line_id": self.line.id, "quantity": 1}]},
        )
        self.assertEqual(resp.status_code, 400)

    def test_non_cashier_forbidden(self) -> None:
        nobody = User.objects.create_user(username="nobody", password="pw")  # noqa: S106
        client = Client()
        client.login(username="nobody", password="pw")
        resp = self._post(
            client,
            {"order_id": self.order.id, "lines": [{"line_id": self.line.id, "quantity": 1}]},
        )
        self.assertEqual(resp.status_code, 403)
        self.line.refresh_from_db()
        self.assertEqual(self.line.quantity, 2)

    def _prepaid_order(self, *, total: str, paid: str) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="ready_pickup",
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            fulfilment_type="pickup",
            payment_method="mollie",
            total=Decimal(total),
        )
        Payment.objects.create(
            order=order,
            method="mollie",
            amount=Decimal(paid),
            status="paid",
            paid_at=timezone.now(),
        )
        return order

    def test_refund_endpoint_records_cash_back(self) -> None:
        order = self._prepaid_order(total="6.00", paid="10.00")
        resp = self.cashier_client.post(
            "/api/pickup/refund/",
            data=json.dumps(
                {
                    "order_id": order.id,
                    "expected_refund": "4.00",
                    "idempotency_key": str(uuid4()),
                }
            ),
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["terug_saldo"], "0.00")
        self.assertEqual(Refund.objects.filter(payment__order=order).count(), 1)

    def test_refund_endpoint_mismatch_400(self) -> None:
        order = self._prepaid_order(total="6.00", paid="10.00")
        resp = self.cashier_client.post(
            "/api/pickup/refund/",
            data=json.dumps(
                {
                    "order_id": order.id,
                    "expected_refund": "3.00",
                    "idempotency_key": str(uuid4()),
                }
            ),
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(Refund.objects.filter(payment__order=order).count(), 0)

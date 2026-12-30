"""Losse bon (docs/features/kassa-upsell-gefactureerd.md): contant en de buitendeur.

QR, pin, bitcoin en herinneringen: ``tests_losse_bon_betaalpaden``.
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.contrib.auth.models import User
from django.core import mail
from django.test import Client
from django.utils import timezone

from accounts.models import CustomerAccount
from core.middleware import TenantRoutingMiddleware
from core.models import TenantStaff
from core.models.audit_log import AuditLog
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from customers.models import Customer
from kassa.services.checkout import checkout_counter_sale
from orders.models import Order, PickupLocation
from orders.services.losse_bon import LosseBon, losse_bon_voor
from products.models import PriceCategory, Product, ProductPrice

_RECEIPT_PATH = "kassa.services.checkout.enqueue_receipt"


class _LosseBonFixture:
    """Afhaalorder van een echte klant (wholesale) + een product met twee prijzen."""

    def _setup_losse_bon(self) -> None:
        tenant = self.tenant  # type: ignore[attr-defined]
        self.wholesale = PriceCategory.objects.create(
            tenant=tenant, slug="wholesale", name="Groothandel", display_incl_vat=True
        )
        self.klant = Customer.objects.create(
            tenant=tenant,
            name="Annemiek",
            email="annemiek@example.com",
            price_category=self.wholesale,
        )
        self.location = PickupLocation.objects.create(tenant=tenant, name="Winkel")
        self.afhaal = Order.objects.create(
            tenant=tenant,
            customer=self.klant,
            status="processing",
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            pickup_location=self.location,
            fulfilment_type="pickup",
            payment_method="mollie",
            total=Decimal("14.00"),
            order_number="KRS-TEST-2077",
        )
        self.product = Product.objects.create(
            tenant=tenant,
            name="Speculaas",
            is_active=True,
            vat_category=self.vat_laag,  # type: ignore[attr-defined]
        )
        ProductPrice.objects.create(
            product=self.product,
            category=self.price_category,  # type: ignore[attr-defined]
            price=Decimal("6.50"),
        )
        ProductPrice.objects.create(
            product=self.product, category=self.wholesale, price=Decimal("5.00")
        )

    def _lines(self, qty: int = 2) -> list[dict[str, Any]]:
        return [{"product_id": self.product.pk, "quantity": qty, "selected_option_ids": []}]


class LosseBonContantTests(_LosseBonFixture, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self._setup_losse_bon()

    def _verkoop(self, losse_bon: LosseBon | None) -> Order:
        return checkout_counter_sale(
            tenant=self.tenant,
            lines=self._lines(2),
            method="contant",
            idempotency_key=uuid4(),
            losse_bon=losse_bon,
        ).order

    @patch(_RECEIPT_PATH, return_value=True)
    def test_contant_op_naam_van_klant_met_klantprijs(self, _send: MagicMock) -> None:
        order = self._verkoop(losse_bon_voor(self.tenant, self.afhaal.pk))
        self.assertEqual(order.fulfilment_type, "counter")
        self.assertEqual(order.status, "completed")
        self.assertEqual(order.customer, self.klant)
        self.assertEqual(order.notes, "Extra bij KRS-TEST-2077")
        self.assertEqual(order.lines.get().unit_price, Decimal("5.00"))  # wholesale, niet 6.50
        self.assertIsNone(order.invoice_id)
        self.assertFalse(order.wants_invoice)
        self.assertEqual(mail.outbox, [])
        audit = AuditLog.objects.get(action="kassa_sale", target_id=order.pk)
        self.assertEqual(audit.field_changes["extra_bij"], "KRS-TEST-2077")

    @patch(_RECEIPT_PATH, return_value=True)
    def test_persoonlijke_korting_telt(self, _send: MagicMock) -> None:
        user = User.objects.create(username="annemiek@example.com")
        CustomerAccount.objects.create(
            user=user,
            customer=self.klant,
            tenant=self.tenant,
            discount_percentage=Decimal("10"),
        )
        order = self._verkoop(losse_bon_voor(self.tenant, self.afhaal.pk))
        self.assertEqual(order.lines.get().unit_price, Decimal("4.50"))  # 5.00 - 10%

    @patch(_RECEIPT_PATH, return_value=True)
    def test_zonder_losse_bon_ongewijzigd(self, _send: MagicMock) -> None:
        order = self._verkoop(None)
        self.assertTrue(order.customer.is_system)
        self.assertEqual(order.notes, "")
        audit = AuditLog.objects.get(action="kassa_sale", target_id=order.pk)
        self.assertNotIn("extra_bij", audit.field_changes)

    @patch(_RECEIPT_PATH, return_value=True)
    def test_afhaalorder_blijft_onaangeroerd(self, _send: MagicMock) -> None:
        self._verkoop(losse_bon_voor(self.tenant, self.afhaal.pk))
        self.afhaal.refresh_from_db()
        self.assertEqual(self.afhaal.total, Decimal("14.00"))
        self.assertEqual(self.afhaal.lines.count(), 0)


class LosseBonViewTests(_LosseBonFixture, TwoTenantTestCase):
    """De buitendeur: `extra_bij_order_id` op het contant-endpoint."""

    def setUp(self) -> None:
        super().setUp()
        self._setup_losse_bon()
        self.kassa_host = f"kassa.{self.TENANT_DOMAIN}"
        TenantRoutingMiddleware.invalidate_cache()
        self.cashier = User.objects.create_user(username="kassa1", password="pw")  # noqa: S106
        TenantStaff.objects.create(
            user=self.cashier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )
        self.cashier_client = Client()
        self.cashier_client.login(username="kassa1", password="pw")  # noqa: S106

    def _post(self, extra_bij: int) -> Any:
        payload = {
            "lines": [{"product_id": self.product.pk, "quantity": 2}],
            "method": "contant",
            "idempotency_key": str(uuid4()),
            "extra_bij_order_id": extra_bij,
        }
        return self.cashier_client.post(
            "/api/checkout/",
            data=json.dumps(payload),
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )

    @patch(_RECEIPT_PATH, return_value=True)
    def test_contant_met_extra_bij_order(self, _send: MagicMock) -> None:
        response = self._post(self.afhaal.pk)
        self.assertEqual(response.status_code, 200, response.content)
        order = Order.objects.get(pk=response.json()["order_id"])
        self.assertEqual(order.customer, self.klant)

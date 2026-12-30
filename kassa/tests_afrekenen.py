"""Tests voor kassa-afrekenen (counter-order + betaling + bon)."""

from __future__ import annotations

import json
from decimal import Decimal
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.contrib.auth.models import User
from django.test import Client, override_settings

from core.middleware import TenantRoutingMiddleware
from core.models import ActivityLog, TenantStaff
from core.models.audit_log import AuditLog
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from kassa.models import KassaSettings
from kassa.services.checkout import DEFAULT_KASSA_FREE_AMOUNT_CAP, checkout_counter_sale
from orders.models import FreeLinePreset, Order, OrderCreatedVia
from payments.models import Payment
from products.models import Product, ProductPrice

_RECEIPT_PATH = "kassa.services.checkout.enqueue_receipt"


class CheckoutCounterSaleServiceTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.00")
        )

    def _lines(self, qty: int = 2) -> list[dict[str, object]]:
        return [{"product_id": self.product.pk, "quantity": qty, "selected_option_ids": []}]

    @patch(_RECEIPT_PATH, return_value=True)
    def test_happy_contant(self, mock_send: MagicMock) -> None:
        result = checkout_counter_sale(
            tenant=self.tenant, lines=self._lines(2), method="contant", idempotency_key=uuid4()
        )
        order = result.order
        self.assertEqual(order.fulfilment_type, "counter")
        self.assertEqual(order.status, "completed")
        self.assertEqual(order.payment_method, "contant")
        self.assertEqual(order.created_via, OrderCreatedVia.KASSA)
        self.assertGreater(order.total, Decimal("0.00"))
        self.assertEqual(
            Payment.objects.filter(order=order, status="paid", method="contant").count(), 1
        )
        self.assertTrue(order.customer.is_system)  # walk-in
        mock_send.assert_not_called()  # geen e-mail meegegeven
        # Observability COMMIT_8b: toonbankverkoop schrijft een audit-regel.
        self.assertTrue(AuditLog.objects.filter(action="kassa_sale", target_id=order.pk).exists())

    @patch(_RECEIPT_PATH, return_value=True)
    def test_happy_pin(self, _mock_send: MagicMock) -> None:
        result = checkout_counter_sale(
            tenant=self.tenant, lines=self._lines(1), method="pin", idempotency_key=uuid4()
        )
        self.assertEqual(result.order.payment_method, "pin")
        self.assertEqual(result.payment.method, "pin")
        self.assertEqual(result.order.status, "completed")

    @patch(_RECEIPT_PATH, return_value=True)
    def test_kassa_only_product_still_sellable(self, _mock_send: MagicMock) -> None:
        """Borging COMMIT_3: de webshop blokkeert een alleen-kassa-product, de kassa
        mag het juist wel afrekenen (de blokkade zit alleen aan de webshop-kant)."""
        self.product.hide_from_webshop = True
        self.product.save(update_fields=["hide_from_webshop"])
        result = checkout_counter_sale(
            tenant=self.tenant, lines=self._lines(1), method="contant", idempotency_key=uuid4()
        )
        self.assertTrue(result.created)
        self.assertEqual(result.order.status, "completed")

    @patch(_RECEIPT_PATH, return_value=True)
    def test_idempotent_double_submit(self, mock_send: MagicMock) -> None:
        key = uuid4()
        r1 = checkout_counter_sale(
            tenant=self.tenant,
            lines=self._lines(2),
            method="contant",
            idempotency_key=key,
            receipt_email="klant@example.com",
        )
        r2 = checkout_counter_sale(
            tenant=self.tenant,
            lines=self._lines(2),
            method="contant",
            idempotency_key=key,
            receipt_email="klant@example.com",
        )
        self.assertEqual(r1.order.pk, r2.order.pk)
        self.assertEqual(Order.objects.filter(tenant=self.tenant, idempotency_key=key).count(), 1)
        self.assertEqual(Payment.objects.filter(order=r1.order).count(), 1)
        self.assertFalse(r2.created)
        # Bon slechts één keer (geen tweede mail bij dubbel-submit).
        self.assertEqual(mock_send.call_count, 1)

    @patch(_RECEIPT_PATH, return_value=True)
    def test_receipt_sent_when_email_present(self, mock_send: MagicMock) -> None:
        result = checkout_counter_sale(
            tenant=self.tenant,
            lines=self._lines(1),
            method="contant",
            idempotency_key=uuid4(),
            receipt_email="klant@example.com",
        )
        mock_send.assert_called_once()
        self.assertTrue(result.receipt_sent)


class CheckoutTenantIsolationTests(TwoTenantTestCase):
    @patch(_RECEIPT_PATH, return_value=True)
    def test_foreign_product_rejected(self, _mock_send: MagicMock) -> None:
        """Een line met een product van een andere tenant -> ValueError, geen order."""
        other_product = Product.objects.create(
            tenant=self.other_tenant,
            name="Anders",
            is_active=True,
            vat_category=self.other_vat_laag,
        )
        ProductPrice.objects.create(
            product=other_product, category=self.other_price_category, price=Decimal("3.00")
        )
        before = Order.objects.filter(tenant=self.tenant).count()
        with self.assertRaises(ValueError):
            checkout_counter_sale(
                tenant=self.tenant,
                lines=[{"product_id": other_product.pk, "quantity": 1}],
                method="contant",
                idempotency_key=uuid4(),
            )
        self.assertEqual(Order.objects.filter(tenant=self.tenant).count(), before)


@override_settings(ALLOWED_HOSTS=["*"])
class CheckoutViewTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()

        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.00")
        )

        self.cashier = User.objects.create_user(username="kassa1", password="pw")  # noqa: S106
        TenantStaff.objects.create(
            user=self.cashier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )
        self.cashier_client = Client()
        self.cashier_client.login(username="kassa1", password="pw")

    def _payload(self) -> dict[str, object]:
        return {
            "lines": [{"product_id": self.product.pk, "quantity": 2}],
            "method": "contant",
            "idempotency_key": str(uuid4()),
        }

    @patch(_RECEIPT_PATH, return_value=True)
    def test_cashier_checkout_creates_order(self, _mock_send: MagicMock) -> None:
        resp = self.cashier_client.post(
            "/api/checkout/",
            data=json.dumps(self._payload()),
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body["created"])
        self.assertEqual(body["method"], "contant")
        self.assertTrue(Order.objects.filter(pk=body["order_id"], status="completed").exists())

    def test_non_cashier_forbidden(self) -> None:
        User.objects.create_user(username="norole2", password="pw")  # noqa: S106
        client = Client()
        client.login(username="norole2", password="pw")
        resp = client.post(
            "/api/checkout/",
            data=json.dumps(self._payload()),
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )
        self.assertEqual(resp.status_code, 403)


class CheckoutFreeLineServiceTests(MadeFlowTestCase):
    """COMMIT_6: de kassa kan via de checkout-service een vrije regel afrekenen (incl-bedrag)."""

    def setUp(self) -> None:
        super().setUp()
        self.preset = FreeLinePreset.objects.create(
            tenant=self.tenant,
            name="Statiegeld",
            vat_category=self.vat_laag,
            ledger_category="8001",
        )

    def _free_line(self, amount: str = "2.50") -> list[dict[str, object]]:
        # De serializer levert free_amount als Decimal aan de service (DecimalField).
        return [
            {
                "free_amount": Decimal(amount),
                "preset_id": self.preset.pk,
                "description": "Statiegeld",
            }
        ]

    @patch(_RECEIPT_PATH, return_value=True)
    def test_free_line_checkout_creates_order_with_correct_total(self, _mock: MagicMock) -> None:
        result = checkout_counter_sale(
            tenant=self.tenant,
            lines=self._free_line("2.50"),
            method="contant",
            idempotency_key=uuid4(),
            actor=self.user,
        )
        order = result.order
        line = order.lines.get()
        self.assertIsNone(line.product)
        self.assertEqual(line.line_description, "Statiegeld")
        self.assertEqual(line.line_total_incl_vat, Decimal("2.50"))
        self.assertEqual(order.total_incl_vat, Decimal("2.50"))

    @patch(_RECEIPT_PATH, return_value=True)
    def test_free_line_with_quantity_multiplies_total(self, _mock: MagicMock) -> None:
        """4x EUR 2,50 statiegeld -> regel met quantity 4 en totaal EUR 10,00."""
        result = checkout_counter_sale(
            tenant=self.tenant,
            lines=[
                {
                    "free_amount": Decimal("2.50"),
                    "quantity": 4,
                    "preset_id": self.preset.pk,
                    "description": "Statiegeld",
                }
            ],
            method="contant",
            idempotency_key=uuid4(),
            actor=self.user,
        )
        line = result.order.lines.get()
        self.assertEqual(line.quantity, 4)
        self.assertEqual(line.line_total_incl_vat, Decimal("10.00"))

    @patch(_RECEIPT_PATH, return_value=True)
    def test_free_line_logs_audit_with_cashier_actor(self, _mock: MagicMock) -> None:
        result = checkout_counter_sale(
            tenant=self.tenant,
            lines=self._free_line(),
            method="contant",
            idempotency_key=uuid4(),
            actor=self.user,
        )
        log = ActivityLog.objects.get(tenant=self.tenant, action="free_line_sold")
        self.assertEqual(log.target_id, result.order.pk)
        self.assertEqual(log.actor_id, self.user.pk)

    @patch(_RECEIPT_PATH, return_value=True)
    def test_amount_over_default_cap_is_rejected(self, _mock: MagicMock) -> None:
        over_cap = str(DEFAULT_KASSA_FREE_AMOUNT_CAP + Decimal("1.00"))
        with self.assertRaises(ValueError):
            checkout_counter_sale(
                tenant=self.tenant,
                lines=self._free_line(over_cap),
                method="contant",
                idempotency_key=uuid4(),
            )

    @patch(_RECEIPT_PATH, return_value=True)
    def test_amount_over_configured_cap_is_rejected(self, _mock: MagicMock) -> None:
        """Een per-tenant plafond verlaagt de grens: 15 boven een ingestelde 10 = geweigerd."""
        KassaSettings.objects.update_or_create(
            tenant=self.tenant, defaults={"max_free_amount": Decimal("10.00")}
        )
        with self.assertRaises(ValueError):
            checkout_counter_sale(
                tenant=self.tenant,
                lines=self._free_line("15.00"),
                method="contant",
                idempotency_key=uuid4(),
            )

    @patch(_RECEIPT_PATH, return_value=True)
    def test_configured_cap_raises_above_default(self, _mock: MagicMock) -> None:
        """Een hoger ingesteld plafond wint van de default: 260 (> 250) passeert bij cap 300."""
        KassaSettings.objects.update_or_create(
            tenant=self.tenant, defaults={"max_free_amount": Decimal("300.00")}
        )
        result = checkout_counter_sale(
            tenant=self.tenant,
            lines=self._free_line("260.00"),
            method="contant",
            idempotency_key=uuid4(),
            actor=self.user,
        )
        self.assertEqual(result.order.lines.get().line_total_incl_vat, Decimal("260.00"))

    @patch(_RECEIPT_PATH, return_value=True)
    def test_free_line_double_submit_is_idempotent(self, _mock: MagicMock) -> None:
        key = uuid4()
        r1 = checkout_counter_sale(
            tenant=self.tenant, lines=self._free_line(), method="contant", idempotency_key=key
        )
        r2 = checkout_counter_sale(
            tenant=self.tenant, lines=self._free_line(), method="contant", idempotency_key=key
        )
        self.assertEqual(r1.order.pk, r2.order.pk)
        self.assertFalse(r2.created)

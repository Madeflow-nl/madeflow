"""Tests voor de in-page split-success-card (COMMIT_7).

Borgt:
- `_split_success_card.html` wordt geinclude in order_detail.html.
- Success-card heeft de juiste copy en Alpine-bindings.
- `executeSplit` success-pad in order-detail-split.js gebruikt geen
  `alert()` en geen `window.location.reload()` meer.
- `summarizeMailStatus` helper bestaat voor mail-status-text-rendering.
- Backend `execute_split` retourneert `mail_status` in response (voor JS).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from django.contrib.auth.models import User
from django.core import mail
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase
from customers.models import Customer
from orders.models import Order, OrderLine, PickupLocation
from orders.services.order_split import OrderSplitService
from products.models import Product


class SuccessCardRenderTestBase(TestCase):
    def setUp(self) -> None:
        self.user = User.objects.create_user(
            username="baker", password="testpass123", is_staff=True
        )
        self.client = Client()
        self.tenant = Tenant.objects.get(pk=1)
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="baker", password="testpass123")
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Test Klant", email="test@example.com"
        )
        self.location = PickupLocation.objects.create(name="Winkel", tenant=self.tenant)
        self.product = Product.objects.create(name="Croissant", tenant=self.tenant)

    def _create_order(self, **kwargs: Any) -> Order:
        defaults: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "processing",
            "order_date": timezone.now(),
            "pickup_date": timezone.localdate(),
            "pickup_location": self.location,
            "total": Decimal("25.00"),
            "is_seen": True,
            "fulfilment_type": "pickup",
        }
        defaults.update(kwargs)
        order = Order.objects.create(**defaults)
        OrderLine.objects.create(
            order=order, product=self.product, quantity=2, unit_price=Decimal("12.50")
        )
        return order

    def _get_html(self, order: Order) -> str:
        url = reverse("orders:detail", kwargs={"order_id": order.pk})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        return response.content.decode("utf-8")


class SuccessCardIncludeTests(SuccessCardRenderTestBase):
    def test_success_card_included(self) -> None:
        order = self._create_order()
        html = self._get_html(order)
        self.assertIn("split-success-card", html)
        self.assertIn("Splitsen voltooid", html)

    def test_success_card_has_x_show_binding(self) -> None:
        order = self._create_order()
        html = self._get_html(order)
        self.assertIn('x-show="splitSuccess"', html)

    def test_success_card_renders_children_loop(self) -> None:
        order = self._create_order()
        html = self._get_html(order)
        self.assertIn("splitSuccess.children", html)
        self.assertIn("split-success-card__link", html)

    def test_success_card_uses_mail_status_text(self) -> None:
        order = self._create_order()
        html = self._get_html(order)
        self.assertIn("mailStatusText", html)

    def test_success_card_no_refresh_nag(self) -> None:
        """E2E-feedback: oude 'Vernieuw de pagina'-tekst weg, vervangen
        door positieve hint die naar deelorders verwijst."""
        order = self._create_order()
        html = self._get_html(order)
        self.assertNotIn("Vernieuw de pagina", html)
        self.assertIn("Klik direct op een deelorder hierboven", html)


class SuccessCardJsBehaviourTests(TestCase):
    """Borgt dat order-detail-split.js geen alert/reload meer doet."""

    def _js(self, name: str) -> str:
        path = Path(__file__).resolve().parent.parent / "static" / "js" / name
        return path.read_text()

    def test_no_alert_in_split_js(self) -> None:
        self.assertNotIn("alert(messageHTML)", self._js("order-detail-split.js"))

    def test_no_page_reload_in_split_js(self) -> None:
        self.assertNotIn("window.location.reload()", self._js("order-detail-split.js"))

    def test_summarize_mail_status_present(self) -> None:
        content = self._js("order-detail-split.js")
        self.assertIn("function summarizeMailStatus", content)
        self.assertIn("Bevestigingsmail is verzonden", content)
        self.assertIn("recurring-bestelling heeft eigen mail-pad", content)
        self.assertIn("toonbankverkoop", content)

    def test_success_path_sets_split_success(self) -> None:
        content = self._js("order-detail-split.js")
        self.assertIn("self.splitSuccess = {", content)
        self.assertIn("self.splitModalOpen = false", content)


class ExecuteSplitMailStatusInResponseTests(MadeFlowTestCase):
    """Backend stuurt mail_status mee in execute_split response (voor de UI)."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", type="shop", is_active=True
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BROOD-01",
            is_active=True,
            vat_category=self.vat_laag,
        )
        self.parent = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            pickup_date=date.today(),
            pickup_location=self.location,
            total=Decimal("20.00"),
            total_tax=Decimal("1.65"),
            payment_method="mollie",
        )
        self.line = OrderLine.objects.create(
            order=self.parent,
            product=self.product,
            quantity=4,
            unit_price=Decimal("5.00"),
            total_price=Decimal("20.00"),
            total_tax=Decimal("1.65"),
            tax_rate=Decimal("0.0900"),
        )

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_execute_split_response_contains_mail_status(self) -> None:
        mail.outbox = []
        service = OrderSplitService()
        today = date.today().isoformat()
        result = service.execute_split(
            order=self.parent,
            child_count=2,
            allocations={self.line.id: {"1": 2, "2": 2}},
            child_pickup_dates={"1": today, "2": today},
            actor=self.user,
        )
        self.assertTrue(result["split_ok"], f"Split mislukt: {result}")
        self.assertIn("mail_status", result)
        self.assertEqual(len(result["mail_status"]), 2)
        for status in result["mail_status"].values():
            self.assertEqual(status, "sent")

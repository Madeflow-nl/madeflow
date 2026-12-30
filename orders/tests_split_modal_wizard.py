"""Tests voor de split-modal wizard B2 (mobile, COMMIT_6).

Verifieert dat de wizard-template wordt geinclude in order_detail.html en de
juiste copy + Alpine-bindings bevat. Daadwerkelijke viewport-switch en
stepper-gedrag zit in JavaScript (Alpine + matchMedia) en wordt op
feature-server via browser-render-check + smaak-akkoord gevalideerd.

Borgt ook dat het oude split-state-blok niet meer in `static/js/order-detail.js`
zit (JS-extractie naar `static/js/order-detail-split.js`).
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import Tenant, TenantStaff
from customers.models import Customer
from orders.models import Order, OrderLine, PickupLocation
from products.models import Product


class WizardRenderTestBase(TestCase):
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
            order=order, product=self.product, quantity=4, unit_price=Decimal("5.00")
        )
        return order

    def _get_html(self, order: Order) -> str:
        url = reverse("orders:detail", kwargs={"order_id": order.pk})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        return response.content.decode("utf-8")


class WizardTemplateIncludeTests(WizardRenderTestBase):
    def test_wizard_template_included(self) -> None:
        order = self._create_order()
        html = self._get_html(order)
        self.assertIn("split-wizard", html)
        self.assertIn("splitViewMode === 'wizard'", html)
        self.assertIn("splitViewMode === 'table'", html)

    def test_wizard_step_labels(self) -> None:
        order = self._create_order()
        html = self._get_html(order)
        self.assertIn("1. Datums", html)
        self.assertIn("2. Verdelen", html)

    def test_wizard_navigation_buttons(self) -> None:
        order = self._create_order()
        html = self._get_html(order)
        self.assertIn("Volgende →", html)
        self.assertIn("← Terug", html)
        self.assertIn("wizardNext()", html)
        self.assertIn("wizardBack()", html)

    def test_wizard_stepper_methods_referenced(self) -> None:
        order = self._create_order()
        html = self._get_html(order)
        self.assertIn("stepperInc(line.id, j)", html)
        self.assertIn("stepperDec(line.id, j)", html)


class WizardFooterVisibilityTests(WizardRenderTestBase):
    def test_footer_actions_show_only_on_step2_in_wizard(self) -> None:
        """Footer-Splitsen alleen op stap 2 of in tabel-mode (anders verwarrend)."""
        order = self._create_order()
        html = self._get_html(order)
        self.assertIn("splitViewMode === 'table' || splitWizardStep === 2", html)


class WizardScriptIncludeTests(WizardRenderTestBase):
    def test_order_detail_split_js_loaded_before_order_detail_js(self) -> None:
        """Split-script moet vóór order-detail.js komen want die definieert
        window.installSplitState die order-detail.js' init() aanroept."""
        order = self._create_order()
        html = self._get_html(order)
        split_idx = html.find("order-detail-split.js")
        detail_idx = html.find("order-detail.js")
        self.assertGreater(split_idx, 0, "order-detail-split.js niet geladen")
        self.assertGreater(detail_idx, 0, "order-detail.js niet geladen")
        self.assertLess(
            split_idx,
            detail_idx,
            "order-detail-split.js moet vóór order-detail.js komen",
        )


class JSExtractionInvariantTests(TestCase):
    """Borgt dat de split-state niet langer in order-detail.js zit."""

    def _js_path(self, name: str) -> Path:
        return Path(__file__).resolve().parent.parent / "static" / "js" / name

    def test_split_state_removed_from_order_detail_js(self) -> None:
        content = self._js_path("order-detail.js").read_text()
        # Top-level state-keys verhuisd
        self.assertNotIn("splitModalOpen: false,", content)
        self.assertNotIn("splitChildCount: 2,", content)
        # Methodes verhuisd
        self.assertNotIn("openSplitModal: function", content)
        self.assertNotIn("executeSplit: function", content)
        self.assertNotIn("splitDistributeEvenly: function", content)

    def test_split_state_present_in_split_js(self) -> None:
        content = self._js_path("order-detail-split.js").read_text()
        self.assertIn("self.splitModalOpen = false", content)
        self.assertIn("self.openSplitModal", content)
        self.assertIn("self.executeSplit", content)
        self.assertIn("self.splitDistributeEvenly", content)
        # Wizard-state
        self.assertIn("self.splitWizardStep", content)
        self.assertIn("self.splitViewMode", content)
        # Viewport-detection
        self.assertIn("matchMedia('(max-width: 720px)')", content)

    def test_install_hook_in_order_detail_js(self) -> None:
        content = self._js_path("order-detail.js").read_text()
        self.assertIn("window.installSplitState(this)", content)

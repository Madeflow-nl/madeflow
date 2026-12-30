"""Tests voor de split-modal B1 (desktop redesign, COMMIT_5).

Verifieert dat de modal-template de nieuwe chip-selector, globale verdeel-
knoppen, pickup-date-in-kolomheader en totalen-rij rendert. JS-gedrag
(`childTotal`, `splitDistributeEvenly`, `splitReset`) is Alpine-reactief en
buiten scope van Django assertContains-tests; die wordt op feature-server
via browser-render-check + smaak-akkoord gevalideerd.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import Tenant, TenantStaff
from customers.models import Customer
from orders.models import Order, OrderLine, PickupLocation
from products.models import Product


class SplitModalDesktopTestBase(TestCase):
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
            "total": Decimal("50.00"),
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


class SplitModalChipSelectorTests(SplitModalDesktopTestBase):
    def test_chip_selector_replaces_dropdown(self) -> None:
        order = self._create_order()
        html = self._get_html(order)
        # Nieuw: chip-selector class
        self.assertIn("split-child-count-chips", html)
        self.assertIn('role="radiogroup"', html)
        # Oud: <select id="split-child-count"> moet weg zijn
        self.assertNotIn('id="split-child-count"', html)


class SplitModalGlobalActionsTests(SplitModalDesktopTestBase):
    def test_verdeel_evenredig_button_present(self) -> None:
        order = self._create_order()
        html = self._get_html(order)
        self.assertIn("Verdeel evenredig", html)
        self.assertIn("splitDistributeEvenly()", html)

    def test_reset_button_present(self) -> None:
        order = self._create_order()
        html = self._get_html(order)
        self.assertIn("splitReset()", html)

    def test_old_autofill_per_row_button_removed(self) -> None:
        """Vervangen door globale verdeel-knoppen."""
        order = self._create_order()
        html = self._get_html(order)
        self.assertNotIn("Alles naar #1", html)
        self.assertNotIn("autoFillLine(", html)


class SplitModalHeaderPickupDatesTests(SplitModalDesktopTestBase):
    def test_pickup_date_in_column_header(self) -> None:
        order = self._create_order()
        html = self._get_html(order)
        # Pickup-date input zit nu in de <th> via split-child-header__date
        self.assertIn("split-child-header__date", html)
        # Oude losse sectie boven de tabel ('child-pickup-dates-section') weg
        self.assertNotIn('id="child-pickup-dates-section"', html)

    def test_column_header_shows_deel_label(self) -> None:
        order = self._create_order()
        html = self._get_html(order)
        self.assertIn("Deel #", html)


class SplitModalTotalsRowTests(SplitModalDesktopTestBase):
    def test_totals_row_present(self) -> None:
        order = self._create_order()
        html = self._get_html(order)
        self.assertIn("split-totals-row", html)
        self.assertIn("Totaal per deel", html)
        # childTotal-getter wordt gebruikt
        self.assertIn("childTotal(", html)


class SplitModalPrimaryActionTests(SplitModalDesktopTestBase):
    def test_primary_action_label_uses_chip_count(self) -> None:
        order = self._create_order()
        html = self._get_html(order)
        # De primary knop in de footer toont "Splitsen in N deelorders" (vertaalde zin met %(aantal)s)
        self.assertIn(
            "'Splitsen in %(aantal)s deelorders'.split('%(aantal)s').join(splitChildCount)", html
        )


class SplitModalNotRenderedForSplitOrderTests(SplitModalDesktopTestBase):
    def test_split_parent_does_not_render_modal(self) -> None:
        """COMMIT_4 verbergt de modal voor split-parent (hydration-vrij)."""
        order = self._create_order()
        order.is_split_parent = True
        order.save(update_fields=["is_split_parent"])
        html = self._get_html(order)
        self.assertNotIn('id="split-modal"', html)
        self.assertNotIn("split-child-count-chips", html)

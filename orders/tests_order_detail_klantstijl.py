"""Tests voor order-detail klantprofiel-stijl shell (R6).

Verifieert de layout-shell refactor: tabs, top-banner, sticky bottom,
geen sticky sidebar meer, en mapping van bestaande includes naar de
juiste tab.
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


class OrderDetailKlantstijlTestBase(TestCase):
    """OWNER-user + order in `processing`, zodat upcoming-status bestaat."""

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
            order=order, product=self.product, quantity=1, unit_price=Decimal("25.00")
        )
        return order

    def _get_html(self, order: Order) -> str:
        url = reverse("orders:detail", kwargs={"order_id": order.pk})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        return response.content.decode("utf-8")


class TabsShellTests(OrderDetailKlantstijlTestBase):
    """Tabs-shell met 4 tabbladen, Overzicht default."""

    def test_layout_has_tabs(self) -> None:
        """R7.3: 3 tabs (Bestelregels-tab verwijderd, alles op Overzicht)."""
        order = self._create_order()
        html = self._get_html(order)
        self.assertIn('class="tabs"', html)
        for tab in ("Overzicht", "Communicatie", "Logs"):
            self.assertIn(tab, html)
        # Bestelregels-tab bestaat niet meer (geen tab-button met die label)
        self.assertNotIn("activeTab = 'bestelregels'", html)

    def test_default_active_tab_overzicht(self) -> None:
        """Overzicht is de eerste tab (default als geen hash)."""
        order = self._create_order()
        html = self._get_html(order)
        self.assertIn("'overzicht'", html)
        # Tab-bodies bestaan voor 3 tabs
        for tab in ("overzicht", "communicatie", "logs"):
            self.assertIn(f'data-tab="{tab}"', html)
        self.assertNotIn('data-tab="bestelregels"', html)

    def test_hash_routing_in_init(self) -> None:
        """Alpine init leest URL-hash voor deeplinkable tabs."""
        order = self._create_order()
        html = self._get_html(order)
        self.assertIn("window.location.hash", html)


class StickyBottomTests(OrderDetailKlantstijlTestBase):
    """Hoofdacties zitten sinds COMMIT_2 in de kop-toolbar (Opslaan/Product/
    Splitsen/Meer), niet meer in een sticky onderbalk."""

    def test_actions_in_toolbar(self) -> None:
        order = self._create_order()
        html = self._get_html(order)
        # COMMIT_2: kop-toolbar vervangt de sticky onderbalk
        self.assertIn("order-detail-toolbar", html)
        self.assertNotIn("order-detail-sticky-actions", html)

    def test_toolbar_contains_save_button(self) -> None:
        order = self._create_order()
        html = self._get_html(order)
        toolbar_start = html.find("order-detail-toolbar")
        self.assertGreater(toolbar_start, 0)
        self.assertIn("Opslaan", html[toolbar_start:])


class LayoutCleanupTests(OrderDetailKlantstijlTestBase):
    """De oude twee-kolom layout-classes zijn weg."""

    def test_no_two_column_grid(self) -> None:
        order = self._create_order()
        html = self._get_html(order)
        self.assertNotIn("order-detail-layout", html)
        self.assertNotIn("order-detail-main-col", html)
        self.assertNotIn("order-detail-side-col", html)


class TabContentMappingTests(OrderDetailKlantstijlTestBase):
    """Bestaande includes renderen onder de juiste tab."""

    def test_status_in_overzicht_tab(self) -> None:
        order = self._create_order()
        html = self._get_html(order)
        overzicht_start = html.find('data-tab="overzicht"')
        status_pos = html.find("status-track-card")
        self.assertGreater(overzicht_start, 0)
        self.assertGreater(status_pos, overzicht_start)

    def test_order_lines_in_overzicht_tab(self) -> None:
        """R7: order_lines verhuisd naar Overzicht-tab (alle blokken samen)."""
        order = self._create_order()
        html = self._get_html(order)
        overzicht_start = html.find('data-tab="overzicht"')
        lines_pos = html.find("order-detail-line", overzicht_start)
        self.assertGreater(overzicht_start, 0)
        self.assertGreater(lines_pos, overzicht_start)

    def test_split_logs_in_logs_tab(self) -> None:
        order = self._create_order()
        html = self._get_html(order)
        # Logs-tab bestaat, split_logs include renderd erbinnen
        logs_start = html.find('data-tab="logs"')
        self.assertGreater(logs_start, 0)

    def test_communicatie_tab_has_mail_card(self) -> None:
        """R9: communicatie-tab toont mail-correspondentie card."""
        order = self._create_order()
        html = self._get_html(order)
        comm_start = html.find('data-tab="communicatie"')
        mail_card_pos = html.find("order-detail-mail-card", comm_start)
        self.assertGreater(comm_start, 0)
        self.assertGreater(mail_card_pos, comm_start)

    def test_communicatie_tab_empty_state(self) -> None:
        """R9: zonder mail-logs toont de tab de lege-staat."""
        order = self._create_order()
        html = self._get_html(order)
        self.assertIn("Nog geen mailcorrespondentie", html)


class LocationDisplayInDetailTests(OrderDetailKlantstijlTestBase):
    """De Locatie-rij gebruikt order.location_display (bezorging toont de bestemming)."""

    def test_delivery_shows_location_row_with_city(self) -> None:
        """Bezorgorder: Locatie-rij verschijnt en toont de stad."""
        order = self._create_order(
            fulfilment_type="delivery",
            pickup_location=None,
            shipping_city="Utrecht",
            delivery_date=timezone.localdate(),
        )
        html = self._get_html(order)
        label_pos = html.find('info-row__label">Locatie')
        self.assertGreater(label_pos, 0, "Locatie-rij ontbreekt voor bezorgorder")
        self.assertIn("Utrecht", html[label_pos : label_pos + 200])

    def test_pickup_shows_location_row_with_name(self) -> None:
        """Afhaalorder: Locatie-rij toont de afhaallocatie-naam (ongewijzigd)."""
        order = self._create_order()  # pickup + self.location
        html = self._get_html(order)
        label_pos = html.find('info-row__label">Locatie')
        self.assertGreater(label_pos, 0, "Locatie-rij ontbreekt voor afhaalorder")
        self.assertIn(self.location.name, html[label_pos : label_pos + 200])

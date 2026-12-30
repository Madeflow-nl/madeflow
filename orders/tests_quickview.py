"""Tests for QuickView endpoint."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import Tenant, TenantStaff
from customers.models import Customer
from orders.models import Order, OrderLine, PickupLocation
from products.models import PriceCategory, Product
from recurring_orders.models import OrderSchedule, ScheduleOrderLink


class QuickViewTestBase(TestCase):
    """Shared setup for QuickView tests."""

    def setUp(self) -> None:
        self.user = User.objects.create_user(
            username="baker", password="testpass123", is_staff=True
        )
        self.client = Client()
        self.tenant = Tenant.objects.get(pk=1)
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="baker", password="testpass123")
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Test Klant", email="test@example.com", phone="0612345678"
        )
        self.location = PickupLocation.objects.create(name="Winkel Amsterdam", tenant=self.tenant)
        self.product = Product.objects.create(name="Croissant", tenant=self.tenant)

    def _create_order(self, **kwargs: Any) -> Order:
        """Helper to create an order with sensible defaults."""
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
        return Order.objects.create(**defaults)


class QuickViewTests(QuickViewTestBase):
    """Tests for the QuickView endpoint."""

    def test_quickview_returns_200(self) -> None:
        """GET /orders/<pk>/quickview/ returns 200."""
        order = self._create_order()
        url = reverse("orders:order_quickview", kwargs={"pk": order.pk})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)

    def test_quickview_requires_login(self) -> None:
        """Unauthenticated requests redirect to login."""
        order = self._create_order()
        self.client.logout()
        url = reverse("orders:order_quickview", kwargs={"pk": order.pk})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", str(response.get("Location", "")))

    def test_quickview_contains_customer_info(self) -> None:
        """Response contains customer name and email."""
        order = self._create_order()
        url = reverse("orders:order_quickview", kwargs={"pk": order.pk})
        response = self.client.get(url)
        content = response.content.decode("utf-8")
        self.assertIn(self.customer.name, content)
        self.assertIn(self.customer.email, content)
        self.assertIn(self.customer.phone, content)

    def test_quickview_contains_order_lines(self) -> None:
        """Response contains product name and amount."""
        order = self._create_order()
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("3.50"),
        )
        url = reverse("orders:order_quickview", kwargs={"pk": order.pk})
        response = self.client.get(url)
        content = response.content.decode("utf-8")
        self.assertIn(self.product.name, content)
        self.assertIn("2", content)  # quantity

    def test_quickview_shows_order_status_badge(self) -> None:
        """Response contains order status in badge text."""
        order = self._create_order(status="processing")
        url = reverse("orders:order_quickview", kwargs={"pk": order.pk})
        response = self.client.get(url)
        content = response.content.decode("utf-8")
        self.assertIn(order.display_status, content)
        self.assertIn("badge-processing", content)

    def test_quickview_contains_remark(self) -> None:
        """Response contains remark if order.has_remark is True."""
        remark_text = "Graag extra glazuur op de croissants"
        order = self._create_order(notes=remark_text)
        url = reverse("orders:order_quickview", kwargs={"pk": order.pk})
        response = self.client.get(url)
        content = response.content.decode("utf-8")
        self.assertIn(remark_text, content)
        self.assertIn("Opmerking klant", content)

    def test_quickview_remark_handled_styling(self) -> None:
        """Response contains 'remark-handled' class if order status is beyond processing."""
        remark_text = "Belangrijke opmerking"
        order = self._create_order(notes=remark_text, status="completed")
        url = reverse("orders:order_quickview", kwargs={"pk": order.pk})
        response = self.client.get(url)
        content = response.content.decode("utf-8")
        self.assertIn("remark-handled", content)

    def test_quickview_remark_not_handled_for_processing(self) -> None:
        """Response does not contain 'remark-handled' class if order is still processing."""
        remark_text = "Actieve opmerking"
        order = self._create_order(notes=remark_text, status="processing")
        url = reverse("orders:order_quickview", kwargs={"pk": order.pk})
        response = self.client.get(url)
        content = response.content.decode("utf-8")
        # Should have the remark but NOT the handled class
        self.assertIn(remark_text, content)
        self.assertNotIn("remark-handled", content)

    def test_quickview_404_unknown_order(self) -> None:
        """404 for unknown order ID."""
        url = reverse("orders:order_quickview", kwargs={"pk": 99999})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)

    def test_quickview_contains_location(self) -> None:
        """Response contains pickup location name."""
        order = self._create_order()
        url = reverse("orders:order_quickview", kwargs={"pk": order.pk})
        response = self.client.get(url)
        content = response.content.decode("utf-8")
        self.assertIn(self.location.name, content)

    def test_quickview_contains_total(self) -> None:
        """Response contains order total."""
        order = self._create_order(total=Decimal("42.50"))
        url = reverse("orders:order_quickview", kwargs={"pk": order.pk})
        response = self.client.get(url)
        content = response.content.decode("utf-8")
        # Check for either format (42.50 or 42,50 depending on locale)
        self.assertTrue("42.50" in content or "42,50" in content)

    def test_quickview_contains_status_badge(self) -> None:
        """Response contains status badge."""
        order = self._create_order(status="processing")
        url = reverse("orders:order_quickview", kwargs={"pk": order.pk})
        response = self.client.get(url)
        content = response.content.decode("utf-8")
        self.assertIn("badge-processing", content)

    def test_quickview_delivery_shows_city_not_geen_locatie(self) -> None:
        """Bezorgorder toont de stad i.p.v. 'Geen locatie'."""
        order = self._create_order(
            fulfilment_type="delivery",
            pickup_location=None,
            shipping_city="Utrecht",
        )
        url = reverse("orders:order_quickview", kwargs={"pk": order.pk})
        response = self.client.get(url)
        content = response.content.decode("utf-8")
        self.assertIn("Utrecht", content)
        self.assertNotIn("Geen locatie", content)

    def test_quickview_delivery_without_city_shows_bezorging(self) -> None:
        """Bezorgorder zonder stad valt terug op 'Bezorging', nooit 'Geen locatie'."""
        order = self._create_order(
            fulfilment_type="delivery",
            pickup_location=None,
            shipping_city="",
        )
        url = reverse("orders:order_quickview", kwargs={"pk": order.pk})
        response = self.client.get(url)
        content = response.content.decode("utf-8")
        self.assertIn("Bezorging", content)
        self.assertNotIn("Geen locatie", content)

    def test_quickview_pickup_shows_only_afhaal_button(self) -> None:
        """Afhaalorder in processing toont alleen 'Klaar voor afhaal'."""
        order = self._create_order(fulfilment_type="pickup", status="processing")
        url = reverse("orders:order_quickview", kwargs={"pk": order.pk})
        response = self.client.get(url)
        content = response.content.decode("utf-8")
        self.assertIn("Klaar voor afhaal", content)
        self.assertNotIn("Klaar voor verzending", content)

    def test_quickview_delivery_shows_only_verzending_button(self) -> None:
        """Bezorgorder in processing toont alleen 'Klaar voor verzending'."""
        order = self._create_order(
            fulfilment_type="delivery",
            pickup_location=None,
            shipping_city="Utrecht",
            delivery_date=timezone.localdate(),
            status="processing",
        )
        url = reverse("orders:order_quickview", kwargs={"pk": order.pk})
        response = self.client.get(url)
        content = response.content.decode("utf-8")
        self.assertIn("Klaar voor verzending", content)
        self.assertNotIn("Klaar voor afhaal", content)

    def test_quickview_other_tenant_order_404(self) -> None:
        """QuickView van een order van een andere tenant -> 404."""
        other_tenant = Tenant.objects.create(
            name="Andere Bakkerij", slug="ander", domain_verified=True
        )
        PriceCategory.objects.get_or_create(
            tenant=other_tenant,
            slug="retail",
            defaults={"name": "Retail", "display_incl_vat": True, "is_default": True},
        )
        other_customer = Customer.objects.create(
            tenant=other_tenant, name="Andere Klant", email="ander@example.com"
        )
        other_order = Order.objects.create(
            tenant=other_tenant,
            customer=other_customer,
            status="processing",
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            fulfilment_type="delivery",
            shipping_city="Rotterdam",
            total=Decimal("10.00"),
        )
        url = reverse("orders:order_quickview", kwargs={"pk": other_order.pk})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)


class RecurringLabelTests(QuickViewTestBase):
    """Tests voor het herhaling-label in de order-drawer (quickview)."""

    def _attach_schedule(
        self, order: Order, *, is_active: bool, wachtend: bool = False
    ) -> OrderSchedule:
        schedule = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            frequency="weekly",
            start_date=date(2026, 6, 1),
            next_run_date=date(2026, 7, 11),
            is_active=is_active,
            awaiting_confirmation=wachtend,
        )
        ScheduleOrderLink.objects.create(schedule=schedule, order=order, run_date=date(2026, 7, 11))
        return schedule

    def test_active_schedule_shows_next_run_date(self) -> None:
        """Actieve herhaling toont 'volgende <datum>'."""
        order = self._create_order()
        self._attach_schedule(order, is_active=True)
        url = reverse("orders:order_quickview", kwargs={"pk": order.pk})
        response = self.client.get(url)
        self.assertEqual(response.context["recurring_label"], "Wekelijks - volgende 11-07-2026")

    def test_stopped_schedule_shows_gestopt_not_a_date(self) -> None:
        """Gestopte herhaling (is_active=False) belooft geen 'volgende <datum>'."""
        order = self._create_order()
        self._attach_schedule(order, is_active=False)
        url = reverse("orders:order_quickview", kwargs={"pk": order.pk})
        response = self.client.get(url)
        self.assertEqual(response.context["recurring_label"], "Wekelijks - gestopt")
        self.assertNotIn("volgende", response.context["recurring_label"])

    def test_wachtende_aanvraag_heet_niet_gestopt(self) -> None:
        """Wachtend is geen gestopt: hier komt nog brood zodra de klant bevestigt."""
        order = self._create_order()
        self._attach_schedule(order, is_active=False, wachtend=True)
        url = reverse("orders:order_quickview", kwargs={"pk": order.pk})
        response = self.client.get(url)
        self.assertEqual(response.context["recurring_label"], "Wekelijks - wacht op bevestiging")


class OrderLocationDisplayPropertyTests(QuickViewTestBase):
    """Tests voor de gedeelde Order.location_display-property."""

    def test_delivery_with_city_returns_city(self) -> None:
        """Bezorging met stad -> de stad."""
        order = self._create_order(
            fulfilment_type="delivery", pickup_location=None, shipping_city="Utrecht"
        )
        self.assertEqual(order.location_display, "Utrecht")

    def test_delivery_without_city_returns_bezorging(self) -> None:
        """Bezorging zonder stad -> 'Bezorging'."""
        order = self._create_order(
            fulfilment_type="delivery", pickup_location=None, shipping_city=""
        )
        self.assertEqual(order.location_display, "Bezorging")

    def test_pickup_with_location_returns_location_name(self) -> None:
        """Afhaal met locatie -> de locatienaam."""
        order = self._create_order(fulfilment_type="pickup", pickup_location=self.location)
        self.assertEqual(order.location_display, self.location.name)

    def test_pickup_without_location_returns_empty(self) -> None:
        """Afhaal zonder locatie -> lege string (spiegelt de lijst-API)."""
        order = self._create_order(fulfilment_type="pickup", pickup_location=None)
        self.assertEqual(order.location_display, "")

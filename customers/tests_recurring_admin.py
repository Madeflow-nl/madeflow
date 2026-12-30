"""Tests voor de Herhaal-afspraken card op customer_detail + knop op order_detail."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from customers.models import Customer
from orders.models import Order
from recurring_orders.models import OrderSchedule, ScheduleOrderLink


def _make_template_order(tenant: Tenant, customer: Customer) -> Order:
    return Order.objects.create(
        tenant=tenant,
        customer=customer,
        status="processing",
        payment_method="on_account",
        order_date=timezone.now(),
        total=Decimal("10.00"),
        fulfilment_type="pickup",
        pickup_date=date(2026, 6, 1),
    )


class CustomerDetailRecurringCardTests(MadeFlowTestCase):
    """Card 'Herhaal-afspraken' op klant-detail toont actieve schedules."""

    def setUp(self) -> None:
        super().setUp()
        self.template = _make_template_order(self.tenant, self.customer)
        self.url = reverse("customers:detail", kwargs={"customer_id": self.customer.id})

    def test_empty_state_when_no_schedules(self) -> None:
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Herhaal-afspraken", response.content)
        self.assertIn(b"Geen actieve herhaal-afspraken", response.content)

    def test_active_schedule_visible(self) -> None:
        OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.template,
            frequency="weekly",
            start_date=timezone.localdate(),
            next_run_date=timezone.localdate() + timedelta(days=3),
            created_by_tenant=True,
        )
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Wekelijks", response.content)
        self.assertNotIn(b"Geen actieve herhaal-afspraken", response.content)

    def test_inactive_schedule_hidden(self) -> None:
        OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.template,
            frequency="weekly",
            start_date=timezone.localdate(),
            next_run_date=timezone.localdate() + timedelta(days=3),
            is_active=False,
            created_by_tenant=True,
        )
        response = self.client.get(self.url)
        self.assertIn(b"Geen actieve herhaal-afspraken", response.content)

    def test_other_customer_schedule_hidden(self) -> None:
        from customers.models import Customer

        other_customer = Customer.objects.create(
            tenant=self.tenant, name="Andere", email="andere@example.com"
        )
        other_template = _make_template_order(self.tenant, other_customer)
        OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=other_customer,
            template_order=other_template,
            frequency="weekly",
            start_date=timezone.localdate(),
            next_run_date=timezone.localdate() + timedelta(days=3),
            created_by_tenant=True,
        )
        response = self.client.get(self.url)
        self.assertIn(b"Geen actieve herhaal-afspraken", response.content)


class RecurringOverviewTests(MadeFlowTestCase):
    """Backoffice overzichtspagina /herhalingen/ toont schedules cross-customer."""

    def setUp(self) -> None:
        super().setUp()
        self.template = _make_template_order(self.tenant, self.customer)
        self.url = reverse("recurring-overview")

    def test_empty_state(self) -> None:
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Nog geen vaste afspraken", response.content)

    def test_active_schedule_shown(self) -> None:
        OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.template,
            frequency="weekly",
            start_date=timezone.localdate(),
            next_run_date=timezone.localdate() + timedelta(days=3),
            created_by_tenant=True,
        )
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Wekelijks", response.content)
        # De chip "B" op de rij draagt de herkomst als tooltip.
        self.assertIn(b"Aangemaakt door de bakkerij", response.content)

    def test_default_hides_inactive(self) -> None:
        OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.template,
            frequency="weekly",
            start_date=timezone.localdate(),
            next_run_date=timezone.localdate() + timedelta(days=3),
            is_active=False,
            created_by_tenant=True,
        )
        response = self.client.get(self.url)
        self.assertNotIn(b"Wekelijks", response.content)

    def test_status_all_shows_inactive(self) -> None:
        OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.template,
            frequency="weekly",
            start_date=timezone.localdate(),
            next_run_date=timezone.localdate() + timedelta(days=3),
            is_active=False,
            created_by_tenant=True,
        )
        response = self.client.get(self.url + "?status=all")
        self.assertIn(b"Wekelijks", response.content)
        self.assertIn(b"Gestopt", response.content)


class ScheduleLinesPreviewTests(MadeFlowTestCase):
    """Expand-row toont de vaste inhoud (schedule.template) met naam, aantal en bedrag."""

    def setUp(self) -> None:
        super().setUp()
        from orders.models import PickupLocation
        from orders.models.order_line import OrderLine
        from products.models import Product

        self.template = _make_template_order(self.tenant, self.customer)
        self.template.pickup_location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", address="Teststraat 1, 1234 AB Teststad"
        )
        self.template.save(update_fields=["pickup_location"])
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Volkoren Tijgerbrood",
            vat_category=self.vat_laag,
            is_active=True,
        )
        OrderLine.objects.create(
            order=self.template,
            product=self.product,
            quantity=3,
            unit_price=Decimal("4.50"),
            total_price=Decimal("13.50"),
            total_tax=Decimal("1.12"),
            tax_rate=Decimal("0.0900"),
        )
        self.schedule = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.template,
            frequency="weekly",
            start_date=timezone.localdate(),
            next_run_date=timezone.localdate() + timedelta(days=3),
            created_by_tenant=True,
        )
        # Zoals elke herhaling op prod: de vaste inhoud staat op schedule.template.
        from django.apps import apps as live_apps

        from recurring_orders._backfill_schedule_templates import ensure_template_for_schedule

        template_obj, _ = ensure_template_for_schedule(live_apps, self.schedule)
        self.schedule.template = template_obj
        self.schedule.save(update_fields=["template", "updated_at"])

    # De productregels staan sinds het zijpaneel niet meer op de overzichtspagina;
    # wat ze bewijzen staat nu in recurring_orders/tests_views_quickview.py.

    def test_customer_detail_includes_product_name(self) -> None:
        url = reverse("customers:detail", kwargs={"customer_id": self.customer.id})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Volkoren Tijgerbrood", response.content)

    def test_customer_detail_linkt_naar_de_klaarstaande_bestelling(self) -> None:
        """Niet naar de oude startbestelling: die is al lang geleverd (29 sep 2026)."""
        from recurring_orders.models import ScheduleOrderLink

        klaar = _make_template_order(self.tenant, self.customer)
        klaar.pickup_date = timezone.localdate() + timedelta(days=3)
        klaar.save(update_fields=["pickup_date"])
        ScheduleOrderLink.objects.create(
            schedule=self.schedule, order=klaar, run_date=klaar.pickup_date
        )
        url = reverse("customers:detail", kwargs={"customer_id": self.customer.id})
        html = self.client.get(url).content.decode()
        # Alleen de kaart Herhaal-afspraken: de ordertabel eronder linkt elke bestelling.
        kaart = html[html.index("Herhaal-afspraken") :]
        kaart = kaart[: kaart.index("</table>")]
        self.assertIn(reverse("orders:detail", args=[klaar.pk]), kaart)
        self.assertNotIn(reverse("orders:detail", args=[self.template.pk]), kaart)

    def test_customer_detail_toont_de_vaste_inhoud_niet_de_startbestelling(self) -> None:
        """Een product dat alleen nog in de oude template_order staat, wordt niet gebakken."""
        from orders.models.order_line import OrderLine
        from products.models import Product

        oud = Product.objects.create(
            tenant=self.tenant, name="Oud Roggebrood", vat_category=self.vat_laag, is_active=True
        )
        OrderLine.objects.create(
            order=self.template,
            product=oud,
            quantity=1,
            unit_price=Decimal("3.00"),
            total_price=Decimal("3.00"),
            total_tax=Decimal("0.25"),
            tax_rate=Decimal("0.0900"),
        )
        url = reverse("customers:detail", kwargs={"customer_id": self.customer.id})
        response = self.client.get(url)
        self.assertIn(b"Volkoren Tijgerbrood", response.content)
        self.assertNotIn(b"Oud Roggebrood", response.content)


class OrderListRecurringBadgeTests(MadeFlowTestCase):
    """Recurring-badge zichtbaar in order-list API, customer-detail en quickview."""

    def setUp(self) -> None:
        super().setUp()
        self.template = _make_template_order(self.tenant, self.customer)
        self.schedule = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.template,
            frequency="weekly",
            start_date=timezone.localdate(),
            next_run_date=timezone.localdate() + timedelta(days=7),
            created_by_tenant=True,
        )
        # Generated order = order voortgekomen uit cron-run
        self.generated_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            fulfilment_type="pickup",
            pickup_date=timezone.localdate() + timedelta(days=7),
        )
        ScheduleOrderLink.objects.create(
            schedule=self.schedule,
            order=self.generated_order,
            run_date=timezone.localdate() + timedelta(days=7),
        )

    def test_order_list_api_flags_recurring_order(self) -> None:
        response = self.client.get("/orders/api/list/?limit=200&offset=0&period=all")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        flagged = [item for item in data["items"] if item["id"] == self.generated_order.id]
        self.assertEqual(len(flagged), 1)
        self.assertTrue(flagged[0]["is_recurring"])
        self.assertIn("Wekelijks", flagged[0]["recurring_label"])

    def test_order_list_api_does_not_flag_normal_order(self) -> None:
        response = self.client.get("/orders/api/list/?limit=200&offset=0&period=all")
        data = response.json()
        normal = [item for item in data["items"] if item["id"] == self.template.id]
        self.assertEqual(len(normal), 1)
        self.assertFalse(normal[0]["is_recurring"])

    def test_customer_detail_shows_recurring_badge(self) -> None:
        url = reverse("customers:detail", kwargs={"customer_id": self.customer.id})
        response = self.client.get(url + "?start_date=2026-01-01&end_date=2030-12-31")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"badge--recurring", response.content)
        # Frequentie staat in data-tooltip attribuut (custom CSS-tooltip)
        self.assertIn(b'data-tooltip="Wekelijks', response.content)

    def test_quickview_shows_recurring_strip_outside_header(self) -> None:
        # JS verwijdert .quickview-header bij parse, dus de strip moet
        # apart in de body staan met inline tekst.
        url = reverse("orders:order_quickview", kwargs={"pk": self.generated_order.id})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"qv-recurring-strip", response.content)
        self.assertIn(b"Wekelijks", response.content)
        # Badge-strip mag NIET binnen de quickview-header staan
        body = response.content.decode()
        header_end = body.index('class="quickview-header"')
        strip_pos = body.index("qv-recurring-strip")
        self.assertGreater(strip_pos, header_end)


class OrderDetailRecurringButtonTests(MadeFlowTestCase):
    """Knop 'Automatisch herhalen' op order_detail pagina + Alpine modal HTML."""

    def setUp(self) -> None:
        super().setUp()
        self.template = _make_template_order(self.tenant, self.customer)
        self.url = reverse("orders:detail", kwargs={"order_id": self.template.id})

    def test_button_visible_for_staff(self) -> None:
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Automatisch herhalen", response.content)

    def test_modal_includes_frequency_options(self) -> None:
        response = self.client.get(self.url)
        self.assertIn(b"Wekelijks", response.content)
        self.assertIn(b"Specifieke weekdagen", response.content)
        self.assertIn(b"Eigen interval", response.content)

    def test_recurring_js_loaded(self) -> None:
        response = self.client.get(self.url)
        self.assertIn(b"js/webshop/recurring.js", response.content)

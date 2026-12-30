"""Read-overzet tests (COMMIT_7): generate_due_order en mijn-herhalingen lezen
uit `OrderSchedule.template` (ScheduleTemplate) in plaats van `template_order`.

Plus de `verify_template_consistency`-management-command die divergentie tussen
oude en nieuwe FK detecteert.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import Client, override_settings
from django.utils import timezone

from accounts.models import CustomerAccount
from core.models import TenantStaff
from core.test_base import MadeFlowTestCase
from orders.models import Order, PickupLocation
from orders.models.order_line import OrderLine
from products.models import Product, ProductPrice
from recurring_orders.models import (
    OrderSchedule,
)
from recurring_orders.services import create_schedule, generate_due_order


def _make_pickup_setup(testcase: MadeFlowTestCase) -> tuple[PickupLocation, Product]:
    location = PickupLocation.objects.create(
        tenant=testcase.tenant,
        name="Bakkerij",
        address="Teststraat 1, 1234 AB Teststad",
    )
    product = Product.objects.create(
        tenant=testcase.tenant,
        name="Brood",
        vat_category=testcase.vat_laag,
        is_active=True,
    )
    ProductPrice.objects.create(
        product=product, category=testcase.price_category, price=Decimal("5.00")
    )
    return location, product


def _make_template_order_with_line(
    testcase: MadeFlowTestCase, location: PickupLocation, product: Product
) -> Order:
    template = Order.objects.create(
        tenant=testcase.tenant,
        customer=testcase.customer,
        status="processing",
        payment_method="on_account",
        order_date=timezone.now(),
        total=Decimal("10.00"),
        fulfilment_type="pickup",
        pickup_date=date(2026, 6, 1),
        pickup_location=location,
    )
    OrderLine.objects.create(
        order=template,
        product=product,
        quantity=2,
        unit_price=Decimal("5.00"),
        total_price=Decimal("10.00"),
        total_tax=Decimal("0.41"),
        tax_rate=Decimal("0.0900"),
    )
    return template


@override_settings(RECURRING_TEMPLATE_DUAL_WRITE=True)
class GenerateDueOrderReadsFromNewTemplateTests(MadeFlowTestCase):
    """generate_due_order leest regels uit ScheduleTemplate.lines, niet uit Order.lines."""

    def setUp(self) -> None:
        super().setUp()
        CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=True,
        )
        self.location, self.product = _make_pickup_setup(self)
        self.template_order = _make_template_order_with_line(self, self.location, self.product)

    @patch("recurring_orders.services.generate.enqueue")
    def test_build_line_inputs_reads_from_new_template(self, mock_enqueue: MagicMock) -> None:
        """Wijzig ScheduleTemplate.lines + laat template_order.lines anders zijn -
        nieuwe order leest uit ScheduleTemplate.lines.
        """
        schedule = create_schedule(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.template_order,
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=timezone.localdate(),
            created_by_tenant=True,
        )
        schedule.refresh_from_db()
        assert schedule.template is not None

        # Maak ScheduleTemplateLine "anders" dan OrderLine
        schedule.template.lines.update(quantity=7)
        # Origineel: OrderLine quantity=2. Nieuw: ScheduleTemplateLine quantity=7.

        with self.captureOnCommitCallbacks(execute=True):
            order = generate_due_order(schedule)

        assert order is not None
        line = order.lines.first()
        assert line is not None
        self.assertEqual(
            line.quantity, 7, "Order moet uit ScheduleTemplate.lines komen, niet Order"
        )

    @patch("recurring_orders.services.generate.enqueue")
    def test_generate_due_order_skips_schedule_without_template(
        self, mock_enqueue: MagicMock
    ) -> None:
        """Een schedule met template=NULL wordt overgeslagen (fail-closed)."""
        schedule = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.template_order,
            frequency="weekly",
            start_date=timezone.localdate(),
            next_run_date=timezone.localdate(),
            created_by_tenant=True,
            template=None,
        )

        with self.captureOnCommitCallbacks(execute=True):
            order = generate_due_order(schedule)

        self.assertIsNone(order)
        mock_enqueue.assert_not_called()


@override_settings(RECURRING_TEMPLATE_DUAL_WRITE=True, ROOT_URLCONF="shop.urls")
class MijnHerhalingenReadsFromNewTemplateTests(MadeFlowTestCase):
    """Shop-view leest template.lines en toont warning bij template=NULL."""

    def setUp(self) -> None:
        super().setUp()
        self.klant_user = User.objects.create_user(username="klant_rd", password="pw")
        TenantStaff.objects.filter(user=self.klant_user).delete()
        CustomerAccount.objects.create(
            user=self.klant_user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=True,
        )
        self.location, self.product = _make_pickup_setup(self)
        self.template_order = _make_template_order_with_line(self, self.location, self.product)
        self.klant_client = Client()
        self.klant_client.login(username="klant_rd", password="pw")

    def test_mijn_herhalingen_reads_from_new_template(self) -> None:
        """Productnaam komt van ScheduleTemplate.lines, niet Order.lines."""
        schedule = create_schedule(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.template_order,
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=timezone.localdate(),
            created_by_tenant=True,
        )
        schedule.refresh_from_db()
        assert schedule.template is not None

        # Wijzig product op de ScheduleTemplateLine (niet op OrderLine!)
        other_product = Product.objects.create(
            tenant=self.tenant,
            name="Roggebrood",
            vat_category=self.vat_laag,
            is_active=True,
        )
        ProductPrice.objects.create(
            product=other_product, category=self.price_category, price=Decimal("4.20")
        )
        schedule.template.lines.update(product=other_product)

        response = self.klant_client.get("/account/bestellingen/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Roggebrood", response.content)
        self.assertNotIn(b"Brood<", response.content)  # oude product niet zichtbaar

    def test_mijn_herhalingen_shows_warning_for_null_template(self) -> None:
        """Een schedule met template=NULL toont een warning-card, niet de lines."""
        OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.template_order,
            frequency="weekly",
            start_date=timezone.localdate(),
            next_run_date=timezone.localdate() + timedelta(days=3),
            created_by_tenant=True,
            template=None,
        )
        response = self.klant_client.get("/account/bestellingen/")
        self.assertEqual(response.status_code, 200)
        # Warning-copy zichtbaar
        self.assertContains(response, "Deze vaste bestelling kan niet worden geladen")


class VerifyTemplateConsistencyCommandTests(MadeFlowTestCase):
    """`verify_template_consistency` detecteert divergentie tussen oude en nieuwe FK."""

    def setUp(self) -> None:
        super().setUp()
        CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=True,
        )
        self.location, self.product = _make_pickup_setup(self)
        self.template_order = _make_template_order_with_line(self, self.location, self.product)

    def _make_schedule_with_template(self) -> OrderSchedule:
        with override_settings(RECURRING_TEMPLATE_DUAL_WRITE=True):
            schedule = create_schedule(
                tenant=self.tenant,
                customer=self.customer,
                template_order=self.template_order,
                frequency="weekly",
                weekday_mask=[],
                interval_days=None,
                start_date=timezone.localdate(),
                created_by_tenant=True,
            )
        schedule.refresh_from_db()
        return schedule

    def test_verify_template_consistency_ok_on_clean_data(self) -> None:
        """Bij gelijke lines: command rapporteert OK met exit 0."""
        self._make_schedule_with_template()
        out = StringIO()
        call_command("verify_template_consistency", stdout=out)
        self.assertIn("OK:", out.getvalue())

    def test_verify_template_consistency_detects_mismatch(self) -> None:
        """Bij divergentie in quantity: command rapporteert ERROR met exit-code 1."""
        schedule = self._make_schedule_with_template()
        assert schedule.template is not None
        schedule.template.lines.update(quantity=99)  # divergeert met OrderLine (qty=2)

        out = StringIO()
        err = StringIO()
        with self.assertRaises(SystemExit) as ctx:
            call_command("verify_template_consistency", stdout=out, stderr=err)
        self.assertEqual(ctx.exception.code, 1)
        combined = out.getvalue() + err.getvalue()
        self.assertIn("ERROR", combined)
        self.assertIn(str(schedule.id), combined)

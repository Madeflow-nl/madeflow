"""Model-tests voor recurring_orders: velden, constraints, indexen, tenant-isolatie."""

from __future__ import annotations

from decimal import Decimal

from django.db import IntegrityError
from django.utils import timezone

from core.models import Tenant
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from customers.models import Customer
from orders.models import Order
from recurring_orders.models import (
    OrderSchedule,
    ScheduleOrderLink,
    ScheduleTemplate,
    ScheduleTemplateLine,
)


def _make_template_order(tenant: Tenant, customer: Customer) -> Order:
    return Order.objects.create(
        tenant=tenant,
        customer=customer,
        order_date=timezone.now(),
        status="processing",
        total=Decimal("25.00"),
    )


class OrderScheduleModelTests(MadeFlowTestCase):
    """Velddefinities, defaults, unique constraint, db_table."""

    def setUp(self) -> None:
        super().setUp()
        self.template_order = _make_template_order(self.tenant, self.customer)

    def test_minimal_create_with_defaults(self) -> None:
        today = timezone.localdate()
        schedule = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.template_order,
            frequency="weekly",
            start_date=today,
            next_run_date=today,
            created_by_tenant=True,
        )
        self.assertTrue(schedule.is_active)
        self.assertIsNone(schedule.paused_until)
        self.assertIsNone(schedule.last_generated_at)
        self.assertEqual(schedule.weekday_mask, [])
        self.assertIsNone(schedule.interval_days)

    def test_db_table_name(self) -> None:
        self.assertEqual(OrderSchedule._meta.db_table, "recurring_orders_orderschedule")

    def test_unique_constraint_tenant_customer_template(self) -> None:
        today = timezone.localdate()
        OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.template_order,
            frequency="weekly",
            start_date=today,
            next_run_date=today,
            created_by_tenant=True,
        )
        with self.assertRaises(IntegrityError):
            OrderSchedule.objects.create(
                tenant=self.tenant,
                customer=self.customer,
                template_order=self.template_order,
                frequency="monthly",
                start_date=today,
                next_run_date=today,
                created_by_tenant=True,
            )

    def test_awaiting_confirmation_default_is_false(self) -> None:
        today = timezone.localdate()
        schedule = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.template_order,
            frequency="weekly",
            start_date=today,
            next_run_date=today,
            created_by_tenant=True,
        )
        self.assertFalse(schedule.awaiting_confirmation)

    def test_wachtende_herhaling_mag_bestaan(self) -> None:
        """Wacht op bevestiging = inactief plus awaiting_confirmation."""
        today = timezone.localdate()
        schedule = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.template_order,
            frequency="weekly",
            start_date=today,
            next_run_date=today,
            created_by_tenant=True,
            is_active=False,
            awaiting_confirmation=True,
        )
        self.assertFalse(schedule.is_active)
        self.assertTrue(schedule.awaiting_confirmation)

    def test_lopen_en_wachten_tegelijk_wordt_geweigerd(self) -> None:
        """De databaseregel, niet alleen een afspraak in de code."""
        today = timezone.localdate()
        with self.assertRaises(IntegrityError):
            OrderSchedule.objects.create(
                tenant=self.tenant,
                customer=self.customer,
                template_order=self.template_order,
                frequency="weekly",
                start_date=today,
                next_run_date=today,
                created_by_tenant=True,
                is_active=True,
                awaiting_confirmation=True,
            )

    def test_bestaande_herhaling_kan_niet_stilletjes_op_wachtend(self) -> None:
        """Ook een update langs de constraint: een lopende herhaling zetten op
        wachtend zonder hem uit te zetten, moet stuklopen."""
        today = timezone.localdate()
        schedule = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.template_order,
            frequency="weekly",
            start_date=today,
            next_run_date=today,
            created_by_tenant=True,
        )
        schedule.awaiting_confirmation = True
        with self.assertRaises(IntegrityError):
            schedule.save(update_fields=["awaiting_confirmation"])

    def test_index_on_tenant_next_run_date_is_active(self) -> None:
        index_fields = {tuple(idx.fields) for idx in OrderSchedule._meta.indexes}
        self.assertIn(("tenant", "next_run_date", "is_active"), index_fields)


class ScheduleOrderLinkModelTests(MadeFlowTestCase):
    """Link-tabel: unique constraint, reverse-relation op Order, cascade."""

    def setUp(self) -> None:
        super().setUp()
        self.template_order = _make_template_order(self.tenant, self.customer)
        self.run_order = _make_template_order(self.tenant, self.customer)
        today = timezone.localdate()
        self.schedule = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.template_order,
            frequency="weekly",
            start_date=today,
            next_run_date=today,
            created_by_tenant=True,
        )

    def test_create_link(self) -> None:
        link = ScheduleOrderLink.objects.create(
            schedule=self.schedule,
            order=self.run_order,
            run_date=timezone.localdate(),
        )
        self.assertEqual(link.schedule, self.schedule)
        self.assertEqual(link.order, self.run_order)

    def test_db_table_name(self) -> None:
        self.assertEqual(ScheduleOrderLink._meta.db_table, "recurring_orders_scheduleorderlink")

    def test_reverse_relation_on_order(self) -> None:
        link = ScheduleOrderLink.objects.create(
            schedule=self.schedule,
            order=self.run_order,
            run_date=timezone.localdate(),
        )
        self.assertEqual(self.run_order.schedule_link, link)

    def test_unique_constraint_schedule_run_date(self) -> None:
        run_date = timezone.localdate()
        ScheduleOrderLink.objects.create(
            schedule=self.schedule,
            order=self.run_order,
            run_date=run_date,
        )
        second_order = _make_template_order(self.tenant, self.customer)
        with self.assertRaises(IntegrityError):
            ScheduleOrderLink.objects.create(
                schedule=self.schedule,
                order=second_order,
                run_date=run_date,
            )

    def test_cascade_on_schedule_delete(self) -> None:
        ScheduleOrderLink.objects.create(
            schedule=self.schedule,
            order=self.run_order,
            run_date=timezone.localdate(),
        )
        self.schedule.delete()
        self.assertFalse(ScheduleOrderLink.objects.filter(order=self.run_order).exists())


class TenantIsolationTests(TwoTenantTestCase):
    """Schedules en links lekken niet tussen tenants. TenantQuerySet.for_tenant filtert correct."""

    def setUp(self) -> None:
        super().setUp()
        today = timezone.localdate()
        order_a = _make_template_order(self.tenant, self.customer)
        order_b = _make_template_order(self.other_tenant, self.other_customer)
        self.schedule_a = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=order_a,
            frequency="weekly",
            start_date=today,
            next_run_date=today,
            created_by_tenant=True,
        )
        self.schedule_b = OrderSchedule.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            template_order=order_b,
            frequency="weekly",
            start_date=today,
            next_run_date=today,
            created_by_tenant=True,
        )

    def test_for_tenant_isolates_schedules(self) -> None:
        a_ids = set(OrderSchedule.objects.for_tenant(self.tenant).values_list("id", flat=True))
        b_ids = set(
            OrderSchedule.objects.for_tenant(self.other_tenant).values_list("id", flat=True)
        )
        self.assertEqual(a_ids, {self.schedule_a.id})
        self.assertEqual(b_ids, {self.schedule_b.id})
        self.assertTrue(a_ids.isdisjoint(b_ids))


class ScheduleTemplateModelTests(MadeFlowTestCase):
    """Velden, tenant-isolatie en cross-tenant clean() voor ScheduleTemplate."""

    def setUp(self) -> None:
        super().setUp()
        from orders.models.location import PickupLocation

        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Bakkerij",
            address="Teststraat 1, 1234 AB Teststad",
        )

    def test_schedule_template_create_with_tenant_isolation(self) -> None:
        template = ScheduleTemplate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            payment_method="on_account",
        )
        self.assertEqual(template.tenant_id, self.tenant.id)
        self.assertEqual(template.customer_id, self.customer.id)
        self.assertEqual(template.payment_method, "on_account")
        self.assertIn(template, ScheduleTemplate.objects.for_tenant(self.tenant))

    def test_schedule_template_db_table(self) -> None:
        self.assertEqual(ScheduleTemplate._meta.db_table, "recurring_orders_scheduletemplate")

    def test_schedule_template_cross_tenant_customer_clean_raises(self) -> None:
        """Customer van een andere tenant mag niet aan template gekoppeld worden."""
        from django.core.exceptions import ValidationError

        other_tenant = Tenant.objects.create(name="Other", slug="other-t")
        from products.models import PriceCategory

        other_category = PriceCategory.objects.create(tenant=other_tenant, slug="retail")
        other_customer = Customer.objects.create(
            tenant=other_tenant,
            name="Other Klant",
            email="other@example.com",
            price_category=other_category,
        )
        template = ScheduleTemplate(
            tenant=self.tenant,
            customer=other_customer,
            pickup_location=self.location,
            payment_method="on_account",
        )
        with self.assertRaises(ValidationError):
            template.clean()


class ScheduleTemplateLineModelTests(MadeFlowTestCase):
    """ScheduleTemplateLine: selected_options-JSON + variant-product."""

    def setUp(self) -> None:
        super().setUp()
        from orders.models.location import PickupLocation
        from products.models import Product, ProductPrice

        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Bakkerij",
            address="Teststraat 1, 1234 AB Teststad",
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            vat_category=self.vat_laag,
            is_active=True,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("5.00")
        )
        self.template = ScheduleTemplate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            payment_method="on_account",
        )

    def test_schedule_template_line_with_selected_options(self) -> None:
        line = ScheduleTemplateLine.objects.create(
            template=self.template,
            product=self.product,
            quantity=2,
            selected_options=[
                {"id": "5", "name": "Glutenvrij", "price": "0.50"},
            ],
        )
        self.assertEqual(line.quantity, 2)
        self.assertEqual(len(line.selected_options), 1)
        self.assertEqual(line.selected_options[0]["name"], "Glutenvrij")
        self.assertIn(line, self.template.lines.all())

    def test_schedule_template_line_with_variant_product(self) -> None:
        from products.models import Product, ProductPrice

        variant = Product.objects.create(
            tenant=self.tenant,
            name="Brood variant",
            variant_name="Half",
            vat_category=self.vat_laag,
            parent=self.product,
            is_active=True,
        )
        ProductPrice.objects.create(
            product=variant, category=self.price_category, price=Decimal("3.00")
        )
        line = ScheduleTemplateLine.objects.create(
            template=self.template,
            product=variant,
            quantity=1,
        )
        self.assertEqual(line.product.parent_id, self.product.id)
        self.assertEqual(line.selected_options, [])

    def test_schedule_template_line_default_empty_options(self) -> None:
        line = ScheduleTemplateLine.objects.create(
            template=self.template,
            product=self.product,
            quantity=1,
        )
        self.assertEqual(line.selected_options, [])


class ScheduleTemplateBezorgvormTests(MadeFlowTestCase):
    """De twee vormen van een sjabloon: afhalen met afhaalpunt, bezorgen zonder."""

    def setUp(self) -> None:
        super().setUp()
        from orders.models.location import PickupLocation

        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Bakkerij",
            address="Teststraat 1, 1234 AB Teststad",
        )

    def test_afhaalsjabloon_zonder_afhaalpunt_wordt_geweigerd(self) -> None:
        with self.assertRaises(IntegrityError):
            ScheduleTemplate.objects.create(
                tenant=self.tenant,
                customer=self.customer,
                fulfilment_type="pickup",
                pickup_location=None,
                payment_method="on_account",
            )

    def test_bezorgsjabloon_met_afhaalpunt_wordt_geweigerd(self) -> None:
        with self.assertRaises(IntegrityError):
            ScheduleTemplate.objects.create(
                tenant=self.tenant,
                customer=self.customer,
                fulfilment_type="delivery",
                pickup_location=self.location,
                payment_method="on_account",
            )

    def test_bezorgsjabloon_zonder_afhaalpunt_bestaat_gewoon(self) -> None:
        template = ScheduleTemplate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            fulfilment_type="delivery",
            pickup_location=None,
            payment_method="on_account",
            shipping_name="Restaurant De Lepel",
            shipping_address_1="Keukenstraat 4",
            shipping_postcode="1234 AB",
            shipping_city="Teststad",
            shipping_country="NL",
        )
        template.refresh_from_db()
        self.assertEqual(template.fulfilment_type, "delivery")
        self.assertIsNone(template.pickup_location_id)
        self.assertEqual(template.shipping_address_1, "Keukenstraat 4")

    def test_bestaand_sjabloon_is_standaard_een_afhaalsjabloon(self) -> None:
        template = ScheduleTemplate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            payment_method="on_account",
        )
        self.assertEqual(template.fulfilment_type, "pickup")
        self.assertEqual(template.shipping_address_1, "")

    def test_bezorgsjabloon_van_andere_tenant_is_niet_zichtbaar(self) -> None:
        other_tenant = Tenant.objects.create(name="Other", slug="other-bezorg")
        from products.models import PriceCategory

        other_category = PriceCategory.objects.create(tenant=other_tenant, slug="retail")
        other_customer = Customer.objects.create(
            tenant=other_tenant,
            name="Other Klant",
            email="other-bezorg@example.com",
            price_category=other_category,
        )
        other_template = ScheduleTemplate.objects.create(
            tenant=other_tenant,
            customer=other_customer,
            fulfilment_type="delivery",
            pickup_location=None,
            payment_method="on_account",
            shipping_address_1="Andere weg 9",
        )
        eigen = ScheduleTemplate.objects.for_tenant(self.tenant)
        self.assertNotIn(other_template, eigen)
        self.assertIn(other_template, ScheduleTemplate.objects.for_tenant(other_tenant))

"""Model-tests voor ScheduleExtraLine: aanmaken, partial unique, tenant-isolatie, aantal."""

from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from core.models import Tenant
from core.models.audit_log import ActorType
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from customers.models import Customer
from orders.models import Order, OrderLine
from products.models import Product, VatCategory
from recurring_orders.models import (
    EXTRA_LINE_MAX_QUANTITY,
    EXTRA_LINE_MIN_QUANTITY,
    OrderSchedule,
    ScheduleExtraLine,
)


def _make_schedule(tenant: Tenant, customer: Customer) -> OrderSchedule:
    template_order = Order.objects.create(
        tenant=tenant,
        customer=customer,
        order_date=timezone.now(),
        status="processing",
        total=Decimal("25.00"),
    )
    today = timezone.localdate()
    return OrderSchedule.objects.create(
        tenant=tenant,
        customer=customer,
        template_order=template_order,
        frequency="weekly",
        start_date=today,
        next_run_date=today,
        created_by_tenant=True,
    )


def _make_product(tenant: Tenant, vat_category: VatCategory, name: str) -> Product:
    return Product.objects.create(
        tenant=tenant, name=name, vat_category=vat_category, is_active=True
    )


class ScheduleExtraLineModelTests(MadeFlowTestCase):
    """Velden, db_table, partial unique op open regels, aantal-grenzen."""

    def setUp(self) -> None:
        super().setUp()
        self.schedule = _make_schedule(self.tenant, self.customer)
        self.product = _make_product(self.tenant, self.vat_laag, "Speltbrood")

    def _open_extra(self, quantity: int = 1) -> ScheduleExtraLine:
        return ScheduleExtraLine.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            product=self.product,
            quantity=quantity,
            created_by_actor=ActorType.CUSTOMER,
        )

    def test_aanmaken_met_tenant_product_en_aantal_is_open(self) -> None:
        extra = self._open_extra(quantity=2)
        self.assertEqual(extra.tenant_id, self.tenant.id)
        self.assertEqual(extra.schedule_id, self.schedule.id)
        self.assertEqual(extra.product_id, self.product.id)
        self.assertEqual(extra.quantity, 2)
        self.assertEqual(extra.created_by_actor, ActorType.CUSTOMER)
        self.assertIsNone(extra.consumed_at)
        self.assertIsNone(extra.consumed_order)
        self.assertIsNotNone(extra.created_at)
        self.assertIn(extra, self.schedule.extra_lines.all())

    def test_db_table_name(self) -> None:
        self.assertEqual(ScheduleExtraLine._meta.db_table, "recurring_orders_scheduleextraline")

    def test_tweede_open_regel_voor_zelfde_product_faalt_op_databaseniveau(self) -> None:
        self._open_extra()
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._open_extra()

    def test_open_regel_voor_ander_product_mag_wel(self) -> None:
        self._open_extra()
        ander = _make_product(self.tenant, self.vat_laag, "Krentenbol")
        tweede = ScheduleExtraLine.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            product=ander,
            quantity=1,
            created_by_actor=ActorType.CUSTOMER,
        )
        self.assertEqual(self.schedule.extra_lines.count(), 2)
        self.assertIsNone(tweede.consumed_at)

    def test_na_verbruik_mag_nieuwe_open_regel_voor_zelfde_product(self) -> None:
        verbruikt = self._open_extra()
        run_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            status="processing",
            total=Decimal("30.00"),
        )
        verbruikt.consumed_at = timezone.now()
        verbruikt.consumed_order = run_order
        verbruikt.save(update_fields=["consumed_at", "consumed_order"])

        nieuw = self._open_extra()
        self.assertIsNone(nieuw.consumed_at)
        self.assertEqual(
            ScheduleExtraLine.objects.for_tenant(self.tenant)
            .filter(schedule=self.schedule, product=self.product)
            .count(),
            2,
        )

    def test_verbruikte_regel_overleeft_verwijderen_van_de_order(self) -> None:
        verbruikt = self._open_extra()
        run_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            status="processing",
            total=Decimal("30.00"),
        )
        verbruikt.consumed_at = timezone.now()
        verbruikt.consumed_order = run_order
        verbruikt.save(update_fields=["consumed_at", "consumed_order"])

        run_order.delete()
        verbruikt.refresh_from_db()
        self.assertIsNone(verbruikt.consumed_order)
        self.assertIsNotNone(verbruikt.consumed_at)

    def test_extra_onthoudt_zijn_orderregel_en_overleeft_het_weghalen_ervan(self) -> None:
        # De extra wijst naar precies de regel waar hij in zit, zodat het kruisje
        # niet een vaste regel met hetzelfde product weghaalt. Verdwijnt die regel,
        # dan blijft de extra als historiek staan (verbruikt), maar hoort hij niet
        # meer bij de bestelling (extra_regel_bewaking, koude blik ronde 4).
        extra = self._open_extra()
        run_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            status="processing",
            total=Decimal("30.00"),
        )
        regel = OrderLine.objects.create(
            order=run_order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("3.00"),
            total_price=Decimal("3.00"),
            total_tax=Decimal("0.25"),
            tax_rate=Decimal("0.0900"),
        )
        extra.consumed_at = timezone.now()
        extra.consumed_order = run_order
        extra.consumed_order_line = regel
        extra.save(update_fields=["consumed_at", "consumed_order", "consumed_order_line"])

        regel.delete()
        extra.refresh_from_db()
        self.assertIsNone(extra.consumed_order_line)
        self.assertIsNone(extra.consumed_order)
        self.assertIsNotNone(extra.consumed_at)

    def test_orderregel_is_optioneel(self) -> None:
        self.assertIsNone(self._open_extra().consumed_order_line)

    def test_aantal_onder_minimum_faalt_in_full_clean(self) -> None:
        extra = ScheduleExtraLine(
            tenant=self.tenant,
            schedule=self.schedule,
            product=self.product,
            quantity=EXTRA_LINE_MIN_QUANTITY - 1,
            created_by_actor=ActorType.CUSTOMER,
        )
        with self.assertRaises(ValidationError) as ctx:
            extra.full_clean()
        self.assertIn("quantity", ctx.exception.message_dict)

    def test_aantal_boven_maximum_faalt_in_full_clean(self) -> None:
        extra = ScheduleExtraLine(
            tenant=self.tenant,
            schedule=self.schedule,
            product=self.product,
            quantity=EXTRA_LINE_MAX_QUANTITY + 1,
            created_by_actor=ActorType.CUSTOMER,
        )
        with self.assertRaises(ValidationError) as ctx:
            extra.full_clean()
        self.assertIn("quantity", ctx.exception.message_dict)

    def test_aantal_op_de_grenzen_is_geldig(self) -> None:
        for quantity in (EXTRA_LINE_MIN_QUANTITY, EXTRA_LINE_MAX_QUANTITY):
            extra = ScheduleExtraLine(
                tenant=self.tenant,
                schedule=self.schedule,
                product=self.product,
                quantity=quantity,
                created_by_actor=ActorType.CUSTOMER,
            )
            extra.full_clean()

    def test_onbekende_actor_faalt_in_full_clean(self) -> None:
        extra = ScheduleExtraLine(
            tenant=self.tenant,
            schedule=self.schedule,
            product=self.product,
            quantity=1,
            created_by_actor="robot",
        )
        with self.assertRaises(ValidationError) as ctx:
            extra.full_clean()
        self.assertIn("created_by_actor", ctx.exception.message_dict)

    def test_stoppen_van_schedule_verwijdert_extra_regels_mee(self) -> None:
        """CASCADE: verdwijnt het schedule, dan verdwijnen zijn extra's."""
        self._open_extra()
        self.schedule.delete()
        self.assertEqual(ScheduleExtraLine.objects.for_tenant(self.tenant).count(), 0)


class ScheduleExtraLineTenantIsolationTests(TwoTenantTestCase):
    """`for_tenant()` filtert extra's van de andere tenant weg."""

    def setUp(self) -> None:
        super().setUp()
        schedule_a = _make_schedule(self.tenant, self.customer)
        schedule_b = _make_schedule(self.other_tenant, self.other_customer)
        product_a = _make_product(self.tenant, self.vat_laag, "Brood A")
        product_b = _make_product(self.other_tenant, self.other_vat_laag, "Brood B")
        self.extra_a = ScheduleExtraLine.objects.create(
            tenant=self.tenant,
            schedule=schedule_a,
            product=product_a,
            quantity=1,
            created_by_actor=ActorType.CUSTOMER,
        )
        self.extra_b = ScheduleExtraLine.objects.create(
            tenant=self.other_tenant,
            schedule=schedule_b,
            product=product_b,
            quantity=1,
            created_by_actor=ActorType.STAFF,
        )

    def test_for_tenant_isoleert_extra_regels(self) -> None:
        a_ids = set(ScheduleExtraLine.objects.for_tenant(self.tenant).values_list("id", flat=True))
        b_ids = set(
            ScheduleExtraLine.objects.for_tenant(self.other_tenant).values_list("id", flat=True)
        )
        self.assertEqual(a_ids, {self.extra_a.id})
        self.assertEqual(b_ids, {self.extra_b.id})
        self.assertTrue(a_ids.isdisjoint(b_ids))

    def test_andermans_extra_bestaat_niet_binnen_eigen_tenant(self) -> None:
        with self.assertRaises(ScheduleExtraLine.DoesNotExist):
            ScheduleExtraLine.objects.for_tenant(self.tenant).get(pk=self.extra_b.pk)

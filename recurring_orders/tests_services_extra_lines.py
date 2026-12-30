"""Service-tests voor eenmalig iets extra's bij een vaste bestelling (COMMIT_2)."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.utils import timezone

from accounts.models import CustomerAccount
from core.models import ActivityLog, Tenant
from core.models.audit_log import ActorType
from core.test_base import TwoTenantTestCase
from orders.models import Order, PickupLocation
from orders.models.order_line import OrderLine
from products.models import Product, ProductPrice
from recurring_orders.models import ScheduleExtraLine, ScheduleOrderLink
from recurring_orders.services import create_schedule
from recurring_orders.services.extra_lines import (
    ExtraLineConsumedError,
    InvalidExtraQuantityError,
    add_extra_line,
    extra_gaat_mee_met,
    log_extra_activity,
    open_extra_lines,
    remove_extra_line,
)
from recurring_orders.services.template_edit import (
    CapacityExceededError,
    InactiveScheduleError,
    InvalidProductForTemplateError,
)


class _ExtraLineServiceBase(TwoTenantTestCase):
    """Schedule met template (2x Brood), een extra product Croissant, en een andere tenant."""

    def setUp(self) -> None:
        super().setUp()
        CustomerAccount.objects.create(
            user=self.user, customer=self.customer, tenant=self.tenant, allows_on_account=True
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", address="Teststraat 1, 1234 AB Teststad"
        )
        self.brood = self._product(self.tenant, "Brood", Decimal("5.00"))
        self.croissant = self._product(self.tenant, "Croissant", Decimal("2.00"))
        template_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 6, 1),
            pickup_location=self.location,
        )
        OrderLine.objects.create(
            order=template_order,
            product=self.brood,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.41"),
            tax_rate=Decimal("0.0900"),
        )
        self.schedule = create_schedule(
            tenant=self.tenant,
            customer=self.customer,
            template_order=template_order,
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=timezone.localdate() + timedelta(days=3),
            created_by_tenant=False,
        )
        self.schedule.refresh_from_db()
        assert self.schedule.template is not None

    def _product(self, tenant: Tenant, name: str, price: Decimal) -> Product:
        vat = self.vat_laag if tenant is self.tenant else self.other_vat_laag
        category = self.price_category if tenant is self.tenant else self.other_price_category
        product = Product.objects.create(tenant=tenant, name=name, vat_category=vat, is_active=True)
        ProductPrice.objects.create(product=product, category=category, price=price)
        return product

    def _add(self, product: Product, quantity: int = 1) -> ScheduleExtraLine:
        return add_extra_line(
            self.schedule,
            product,
            quantity,
            actor_user=self.user,
            actor_type=ActorType.CUSTOMER,
        )

    def _run_order(self) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            status="processing",
            total=Decimal("12.00"),
        )

    def _activity(self, action: str) -> list[ActivityLog]:
        return list(
            ActivityLog.objects.for_tenant(self.tenant)
            .filter(action=action, target_type="order_schedule", target_id=self.schedule.pk)
            .order_by("id")
        )


class AddExtraLineTests(_ExtraLineServiceBase):
    def test_toevoegen_maakt_een_open_regel_en_logt(self) -> None:
        extra = self._add(self.croissant, 3)

        self.assertIsNone(extra.consumed_at)
        self.assertEqual(extra.quantity, 3)
        self.assertEqual(extra.created_by_actor, ActorType.CUSTOMER)
        self.assertEqual(list(open_extra_lines(self.schedule)), [extra])
        logs = self._activity("recurring_extra_added")
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0].actor, self.user)
        self.assertEqual(logs[0].changes, {"product_id": self.croissant.pk, "quantity": 3})

    def test_nogmaals_hetzelfde_product_telt_op_in_een_regel(self) -> None:
        eerste = self._add(self.croissant, 1)
        tweede = self._add(self.croissant, 1)

        self.assertEqual(eerste.pk, tweede.pk)
        self.assertEqual(tweede.quantity, 2)
        self.assertEqual(open_extra_lines(self.schedule).count(), 1)
        self.assertEqual(len(self._activity("recurring_extra_added")), 2)

    def test_optellen_boven_maximum_weigert_en_laat_regel_staan(self) -> None:
        self._add(self.croissant, 15)
        with self.assertRaises(InvalidExtraQuantityError):
            self._add(self.croissant, 6)
        self.assertEqual(open_extra_lines(self.schedule).get().quantity, 15)

    def test_product_uit_template_mag_ook_als_extra(self) -> None:
        extra = self._add(self.brood, 1)
        self.assertEqual(extra.product, self.brood)

    def test_gestopt_schedule_weigert(self) -> None:
        self.schedule.is_active = False
        self.schedule.save(update_fields=["is_active"])
        with self.assertRaises(InactiveScheduleError):
            self._add(self.croissant)
        self.assertFalse(open_extra_lines(self.schedule).exists())

    def test_wachtend_op_bevestiging_weigert(self) -> None:
        self.schedule.is_active = False
        self.schedule.awaiting_confirmation = True
        self.schedule.save(update_fields=["is_active", "awaiting_confirmation"])
        with self.assertRaises(InactiveScheduleError):
            self._add(self.croissant)

    def test_product_van_andere_tenant_weigert(self) -> None:
        vreemd = self._product(self.other_tenant, "Vreemd brood", Decimal("4.00"))
        with self.assertRaises(InvalidProductForTemplateError):
            self._add(vreemd)
        self.assertFalse(ScheduleExtraLine.objects.for_tenant(self.tenant).exists())

    def test_inactief_product_weigert(self) -> None:
        self.croissant.is_active = False
        self.croissant.save(update_fields=["is_active"])
        with self.assertRaises(InvalidProductForTemplateError):
            self._add(self.croissant)

    def test_alleen_kassa_en_workshop_weigeren_zoals_de_checkout(self) -> None:
        """POS-4: dezelfde productregels als de checkout, ook voor een extra regel."""
        for veld in ("hide_from_webshop", "is_boeking"):
            with self.subTest(veld=veld):
                product = self._product(self.tenant, f"Apart {veld}", Decimal("3.00"))
                setattr(product, veld, True)
                product.save(update_fields=[veld])
                with self.assertRaises(InvalidProductForTemplateError):
                    self._add(product)
        self.assertFalse(ScheduleExtraLine.objects.for_tenant(self.tenant).exists())

    def test_aantal_nul_en_eenentwintig_weigeren(self) -> None:
        for quantity in (0, 21):
            with self.assertRaises(InvalidExtraQuantityError):
                self._add(self.croissant, quantity)

    def test_dagcap_telt_template_plus_extras_samen(self) -> None:
        """Cap 3 op Brood: template wil er 2, dus nog 1 extra past en 2 niet."""
        self.brood.daily_capacity = 3
        self.brood.save(update_fields=["daily_capacity"])

        with self.assertRaises(CapacityExceededError):
            self._add(self.brood, 2)
        self._add(self.brood, 1)
        with self.assertRaises(CapacityExceededError):
            self._add(self.brood, 1)

    def test_geen_log_bij_weigering(self) -> None:
        with self.assertRaises(InvalidExtraQuantityError):
            self._add(self.croissant, 0)
        self.assertEqual(self._activity("recurring_extra_added"), [])


class RemoveExtraLineTests(_ExtraLineServiceBase):
    def test_verwijderen_haalt_open_regel_weg_en_logt(self) -> None:
        extra = self._add(self.croissant, 2)

        remove_extra_line(extra, actor_user=self.user, actor_type=ActorType.CUSTOMER)

        self.assertFalse(open_extra_lines(self.schedule).exists())
        logs = self._activity("recurring_extra_removed")
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0].changes, {"product_id": self.croissant.pk, "quantity": 2})

    def test_verbruikte_regel_weigert_en_blijft(self) -> None:
        extra = self._add(self.croissant, 1)
        run_order = self._run_order()
        extra.consumed_at = timezone.now()
        extra.consumed_order = run_order
        extra.save(update_fields=["consumed_at", "consumed_order"])

        with self.assertRaises(ExtraLineConsumedError):
            remove_extra_line(extra, actor_user=self.user, actor_type=ActorType.CUSTOMER)
        self.assertTrue(
            ScheduleExtraLine.objects.for_tenant(self.tenant).filter(pk=extra.pk).exists()
        )
        self.assertEqual(self._activity("recurring_extra_removed"), [])


class ExtraGaatMeeMetTests(_ExtraLineServiceBase):
    def test_zonder_gemaakte_bestelling_is_het_next_run_date(self) -> None:
        self.assertEqual(extra_gaat_mee_met(self.schedule), self.schedule.next_run_date)

    def test_met_gemaakte_bestelling_is_het_de_run_erna(self) -> None:
        run_date = self.schedule.next_run_date
        run_order = self._run_order()
        ScheduleOrderLink.objects.create(schedule=self.schedule, order=run_order, run_date=run_date)

        self.assertEqual(extra_gaat_mee_met(self.schedule), run_date + timedelta(days=7))

    def test_capaciteit_wordt_gecheckt_op_de_run_waar_de_extra_aan_hangt(self) -> None:
        """Bestelling voor next_run_date al gemaakt: cap van de run erna telt, niet die van nu."""
        run_date = self.schedule.next_run_date
        # De bestelling ligt vast (afgerond); anders landt de extra sinds 29 sep in
        # die klaarstaande bestelling zelf (extra_in_order) en niet bij de run erna.
        run_order = self._run_order()
        Order.objects.filter(pk=run_order.pk).update(status="completed")
        ScheduleOrderLink.objects.create(schedule=self.schedule, order=run_order, run_date=run_date)
        self.brood.daily_capacity = 2
        self.brood.save(update_fields=["daily_capacity"])

        # Template (2) plus extra (1) = 3 > cap 2 op de run erna: weigeren.
        with self.assertRaises(CapacityExceededError):
            self._add(self.brood, 1)


class LogExtraActivityTests(_ExtraLineServiceBase):
    def test_log_extra_activity_slikt_logfout_en_laat_mutatie_staan(self) -> None:
        """Een falende activity-log mag het klaarzetten nooit terugdraaien."""
        with patch(
            "core.services.activity_log.log_activity", side_effect=RuntimeError("log kapot")
        ):
            extra = self._add(self.croissant, 2)

        self.assertTrue(
            ScheduleExtraLine.objects.for_tenant(self.tenant).filter(pk=extra.pk).exists()
        )
        self.assertEqual(self._activity("recurring_extra_added"), [])

    def test_log_extra_activity_schrijft_product_en_aantal(self) -> None:
        extra = self._add(self.croissant, 4)
        log_extra_activity(self.schedule, extra, self.user, "recurring_extra_consumed")

        logs = self._activity("recurring_extra_consumed")
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0].changes, {"product_id": self.croissant.pk, "quantity": 4})


class LockQuerysetTests(_ExtraLineServiceBase):
    """De lockvariant mag geen join dragen: PostgreSQL weigert dat, SQLite verzwijgt het."""

    def test_lockvariant_lockt_en_joint_niet(self) -> None:
        from recurring_orders.services.extra_lines import lock_open_extra_lines

        query = lock_open_extra_lines(self.schedule).query

        self.assertTrue(query.select_for_update)
        self.assertEqual(
            query.select_related,
            False,
            "select_related op een nullable relatie plus FOR UPDATE breekt op PostgreSQL",
        )

    def test_leesvariant_haalt_het_product_mee_en_lockt_niet(self) -> None:
        query = open_extra_lines(self.schedule).query

        self.assertFalse(query.select_for_update)
        self.assertTrue(query.select_related)

    def test_beide_varianten_geven_dezelfde_rijen(self) -> None:
        from recurring_orders.services.extra_lines import lock_open_extra_lines

        eerste = self._add(self.croissant, 1)

        self.assertEqual(
            [row.pk for row in open_extra_lines(self.schedule)],
            [row.pk for row in lock_open_extra_lines(self.schedule)],
        )
        self.assertEqual(lock_open_extra_lines(self.schedule).get().pk, eerste.pk)


class LeverbaarheidTests(_ExtraLineServiceBase):
    """Wat `create_order` later zou weigeren, weigert de deur nu al."""

    def test_product_dat_die_dag_niet_leverbaar_is_weigert(self) -> None:
        from recurring_orders.services.extra_lines import ProductNietLeverbaarError

        # available_days leeg laten en de dag van de run uitsluiten via available_until.
        self.croissant.available_until = self.schedule.next_run_date - timedelta(days=1)
        self.croissant.save(update_fields=["available_until"])

        with self.assertRaises(ProductNietLeverbaarError):
            self._add(self.croissant, 1)
        self.assertFalse(open_extra_lines(self.schedule).exists())

    def test_product_met_langere_besteltijd_weigert(self) -> None:
        from recurring_orders.services.extra_lines import ProductNietLeverbaarError

        # De run is over drie dagen; een taart met tien dagen besteltijd haalt dat niet.
        self.croissant.min_order_cutoff_days = 10
        self.croissant.save(update_fields=["min_order_cutoff_days"])

        with self.assertRaises(ProductNietLeverbaarError):
            self._add(self.croissant, 1)

    def test_gewoon_product_gaat_er_gewoon_in(self) -> None:
        extra = self._add(self.croissant, 1)
        self.assertEqual(extra.product, self.croissant)

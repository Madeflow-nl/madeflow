"""Echte transacties nodig: TestCase's outer atomic zou de proef maskeren."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, time
from unittest import skipUnless
from unittest.mock import patch

from django.core.cache import cache
from django.db import OperationalError, connection, connections, transaction
from django.test import TransactionTestCase
from django.utils import timezone

from core.models import Tenant
from customers.models import Customer
from orders.models import Order, PickupLocation, PickupSlot
from orders.services.slot_capacity import SlotFullError, check_slot_capacity
from products.models import PriceCategory


@skipUnless(connection.vendor == "postgresql", "Echte PostgreSQL-rijlocks vereist")
class SlotConcurrencyPostgresTests(TransactionTestCase):
    def setUp(self) -> None:
        cache.clear()
        holds = patch("orders.services.slot_capacity.active_holds_count", return_value=0)
        holds.start()
        self.addCleanup(holds.stop)
        self.tenant = Tenant.objects.create(name="Slotproef", slug="slotproef")
        self.tenant.default_slot_capacity = 1
        self.tenant.save(update_fields=["default_slot_capacity"])
        category = PriceCategory.objects.create(tenant=self.tenant, slug="retail", name="Retail")
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Capaciteitstest", price_category=category
        )
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Testwinkel")
        self.day = date(2026, 5, 8)
        PickupSlot.objects.create(
            tenant=self.tenant,
            location=self.location,
            weekday=self.day.isoweekday(),
            start_time=time(10),
            end_time=time(11),
        )

    def _check(self) -> None:
        check_slot_capacity(self.tenant, self.location, self.day, time(10), None)

    def _other_connection(self) -> str:
        try:
            with transaction.atomic():
                with connection.cursor() as cursor:
                    cursor.execute("SET LOCAL lock_timeout = '200ms'")
                self._check()
            return "toegelaten"
        except OperationalError as exc:
            if "lock timeout" not in str(exc):
                raise
            return "wacht op rijlock"
        except SlotFullError:
            return "vol"
        finally:
            connections.close_all()

    def test_lege_slotrij_serialiseert_tot_na_ordercommit(self) -> None:
        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction.atomic():
                self._check()
                self.assertEqual(
                    pool.submit(self._other_connection).result(timeout=5), "wacht op rijlock"
                )
                Order.objects.create(
                    tenant=self.tenant,
                    customer=self.customer,
                    pickup_location=self.location,
                    pickup_date=self.day,
                    pickup_time_start=time(10),
                    order_date=timezone.now(),
                    total=0,
                )
            self.assertEqual(pool.submit(self._other_connection).result(timeout=5), "vol")

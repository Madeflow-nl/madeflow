"""Tests voor de slot-capaciteit-gate bij order-create (COMMIT_6).

NB: de test-DB is sqlite; ``select_for_update`` is daar een no-op, dus een echte
multithread-race wordt niet bewezen (dat draait op Postgres). De gate-LOGICA
(count + holds vs capaciteit) wordt sequentieel getest: vul tot capaciteit, de
volgende faalt.
"""

from __future__ import annotations

from datetime import date, time, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.core import mail
from django.core.cache import cache
from django.utils import timezone

from alerts.models import Alert
from api.tests._base import OrderCreateEndpointTestBase
from core.models import Tenant
from customers.models import Customer
from orders.models import Order, PickupLocation, PickupSlot
from orders.services import slot_hold
from orders.services.order_create import OrderLineInput, create_order
from orders.services.slot_capacity import SlotFullError
from products.models import PriceCategory


@patch("api.views.webshop_order.verify_turnstile", return_value=True)
class OrderCreateCapaciteitEndpointTests(OrderCreateEndpointTestBase):
    """Endpoint-niveau: capaciteit-gate via /api/orders/."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.tenant.time_slots_enabled = True
        self.tenant.default_slot_capacity = 5
        self.tenant.save(update_fields=["time_slots_enabled", "default_slot_capacity"])
        self.location.time_slots_enabled = True
        self.location.save(update_fields=["time_slots_enabled"])
        self.pickup_dt = date.today() + timedelta(days=7)
        self.slot = PickupSlot.objects.create(
            tenant=self.tenant,
            location=self.location,
            weekday=self.pickup_dt.isoweekday(),
            start_time=time(10, 0),
            end_time=time(11, 0),
        )

    def _fill_slot(self, n: int, *, tenant: Tenant | None = None) -> None:
        """Maak n bevestigde orders aan in het blok 10:00 op de pickup-datum."""
        for _ in range(n):
            Order.objects.create(
                tenant=tenant or self.tenant,
                customer=self.existing_customer,
                status="processing",
                order_date=timezone.now(),
                total=Decimal("5.00"),
                pickup_date=self.pickup_dt,
                pickup_location=self.location,
                pickup_time_start=time(10, 0),
            )

    def _payload(self) -> dict[str, object]:
        data = self._pickup_order_data()
        data["pickup_date"] = self.pickup_dt.isoformat()
        data["pickup_time_start"] = "10:00"
        return data

    def test_within_capacity_201(self, _m: MagicMock) -> None:
        self._fill_slot(2)
        resp = self.client.post("/api/orders/", self._payload(), format="json")
        self.assertEqual(resp.status_code, 201)

    def test_full_slot_400(self, _m: MagicMock) -> None:
        self._fill_slot(5)
        resp = self.client.post("/api/orders/", self._payload(), format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("pickup_time_start", resp.json())

    def test_null_slot_always_201(self, _m: MagicMock) -> None:
        self._fill_slot(5)  # blok vol, maar zonder gekozen tijd telt het niet
        data = self._pickup_order_data()
        data["pickup_date"] = self.pickup_dt.isoformat()
        resp = self.client.post("/api/orders/", data, format="json")
        self.assertEqual(resp.status_code, 201)

    def test_other_tenant_orders_do_not_count(self, _m: MagicMock) -> None:
        other = Tenant.objects.create(name="Andere", slug="andere-cap")
        PriceCategory.objects.create(tenant=other, slug="retail", name="Retail", is_default=True)
        other_loc = PickupLocation.objects.create(tenant=other, name="B", time_slots_enabled=True)
        other_cust = Customer.objects.create(tenant=other, name="X", email="x@x.nl")
        for _ in range(5):
            Order.objects.create(
                tenant=other,
                customer=other_cust,
                status="processing",
                order_date=timezone.now(),
                total=Decimal("5.00"),
                pickup_date=self.pickup_dt,
                pickup_location=other_loc,
                pickup_time_start=time(10, 0),
            )
        resp = self.client.post("/api/orders/", self._payload(), format="json")
        self.assertEqual(resp.status_code, 201)


class OrderCreateCapaciteitServiceTests(OrderCreateEndpointTestBase):
    """Service-niveau: fail-closed gate + hold-gedrag (ADR-0002 R2)."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.tenant.time_slots_enabled = True
        self.tenant.default_slot_capacity = 5
        self.tenant.save(update_fields=["time_slots_enabled", "default_slot_capacity"])
        self.location.time_slots_enabled = True
        self.location.save(update_fields=["time_slots_enabled"])
        self.pickup_dt = date.today() + timedelta(days=7)
        PickupSlot.objects.create(
            tenant=self.tenant,
            location=self.location,
            weekday=self.pickup_dt.isoweekday(),
            start_time=time(10, 0),
            end_time=time(11, 0),
        )

    def _create(self, **kwargs: object) -> tuple[Order, str]:
        defaults: dict[str, object] = {
            "customer": self.existing_customer,
            "lines": [OrderLineInput(product_id=self.product.pk, quantity=1)],
            "fulfilment_type": "pickup",
            "payment_method": "cod",
            "tenant": self.tenant,
            "pickup_date": self.pickup_dt,
            "pickup_location": self.location,
            "pickup_time_start": time(10, 0),
        }
        defaults.update(kwargs)
        return create_order(**defaults)  # type: ignore[arg-type]

    def _fill(self, n: int) -> None:
        for _ in range(n):
            Order.objects.create(
                tenant=self.tenant,
                customer=self.existing_customer,
                status="processing",
                order_date=timezone.now(),
                total=Decimal("5.00"),
                pickup_date=self.pickup_dt,
                pickup_location=self.location,
                pickup_time_start=time(10, 0),
            )

    def test_full_raises_slotfull(self) -> None:
        self._fill(5)
        with self.assertRaises(SlotFullError):
            self._create()

    def test_nonexistent_slot_raises(self) -> None:
        with self.assertRaises(ValueError):
            self._create(pickup_time_start=time(14, 0))

    def test_own_hold_not_double_counted(self) -> None:
        # 4 orders + deze sessie's eigen hold = de klant is de 5e (laatste plek).
        self._fill(4)
        slot_hold.claim_hold(self.tenant, self.location, self.pickup_dt, time(10, 0), "sess1")
        order, _ = self._create(session_key="sess1")
        self.assertEqual(order.pickup_time_start, time(10, 0))

    def test_hold_released_after_success(self) -> None:
        slot_hold.claim_hold(self.tenant, self.location, self.pickup_dt, time(10, 0), "sess2")
        self._create(session_key="sess2")
        self.assertFalse(
            slot_hold.session_holds(
                self.tenant, self.location, self.pickup_dt, time(10, 0), "sess2"
            )
        )

    def test_sequential_fill_blocks_overflow(self) -> None:
        # Capaciteit 5: vijf losse creates lukken, de zesde faalt (gate-logica).
        for _ in range(5):
            self._create()
        with self.assertRaises(SlotFullError):
            self._create()

    def test_filling_day_triggers_baker_notification(self) -> None:
        # De order die de dag (1 blok) vol maakt, triggert de bakker-melding.
        self.tenant.notification_preference = "both"
        self.tenant.notification_email = "bakker@example.nl"
        self.tenant.save(update_fields=["notification_preference", "notification_email"])
        self._fill(4)
        self.assertEqual(
            Alert.objects.filter(tenant=self.tenant, alert_type="slot_full").count(), 0
        )
        self._create()  # 5e order -> dag vol
        self.assertEqual(
            Alert.objects.filter(tenant=self.tenant, alert_type="slot_full").count(), 1
        )
        # create_order stuurt ook andere mails; check specifiek de vol-mail.
        slot_full_mails = [m for m in mail.outbox if "Volgeboekt" in m.subject]
        self.assertEqual(len(slot_full_mails), 1)

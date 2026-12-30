"""Tests voor de edit-flow van het afhaal-tijdsblok in de orderdetail (COMMIT_8).

Dekt de service (``update_pickup_slot``), de POST-handler op ``orders:detail``,
het htmx-achtige opties-fragment en de tenant-isolatie. De form-constructie zelf
is getest in ``tests_forms.py``.
"""

from __future__ import annotations

from datetime import time, timedelta
from decimal import Decimal

from django.core import mail
from django.urls import reverse
from django.utils import timezone

from core.models.audit_log import AuditLog
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import Order, PickupLocation, PickupSlot
from orders.services.order_edit import OrderEditNotAllowed, update_pickup_slot
from orders.services.slot_capacity import SlotFullError

# Eerstvolgende maandag strikt in de toekomst (isoweekday 1). De slot/split-guard
# weigert verleden pickup-datums, dus een hardcoded datum rot weg zodra die dag
# voorbij is; daarom relatief aan de testdatum berekend.
_today = timezone.localdate()
MONDAY = _today + timedelta(days=(8 - _today.isoweekday()) % 7 or 7)


class _SlotEditBase(MadeFlowTestCase):
    """Gedeelde fixtures: feature aan, locatie met twee maandag-blokken, 1 order."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.time_slots_enabled = True
        self.tenant.default_slot_capacity = 5
        self.tenant.save(update_fields=["time_slots_enabled", "default_slot_capacity"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel A", time_slots_enabled=True, is_active=True
        )
        for start, end in ((time(9, 0), time(10, 0)), (time(10, 0), time(11, 0))):
            PickupSlot.objects.create(
                tenant=self.tenant,
                location=self.location,
                weekday=1,
                start_time=start,
                end_time=end,
            )
        self.order = self._make_order(pickup_time_start=None)

    def _make_order(self, *, pickup_time_start: time | None) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("5.00"),
            pickup_date=MONDAY,
            pickup_location=self.location,
            pickup_time_start=pickup_time_start,
        )

    def _fill_slot(self, start: time, n: int) -> None:
        for _ in range(n):
            self._make_order(pickup_time_start=start)


class UpdatePickupSlotServiceTests(_SlotEditBase):
    """Service-laag: ``update_pickup_slot``."""

    def test_assign_slot_with_room(self) -> None:
        changed = update_pickup_slot(self.order, time(10, 0), tenant=self.tenant)
        self.assertTrue(changed)
        self.order.refresh_from_db()
        self.assertEqual(self.order.pickup_time_start, time(10, 0))
        self.assertTrue(
            AuditLog.objects.filter(target_id=self.order.pk, action="pickup_slot_changed").exists()
        )

    def test_geen_voorkeur_sets_none(self) -> None:
        order = self._make_order(pickup_time_start=time(10, 0))
        changed = update_pickup_slot(order, None, tenant=self.tenant)
        self.assertTrue(changed)
        order.refresh_from_db()
        self.assertIsNone(order.pickup_time_start)

    def test_unchanged_returns_false(self) -> None:
        order = self._make_order(pickup_time_start=time(10, 0))
        self.assertFalse(update_pickup_slot(order, time(10, 0), tenant=self.tenant))

    def test_nonexistent_slot_raises(self) -> None:
        with self.assertRaises(OrderEditNotAllowed):
            update_pickup_slot(self.order, time(13, 0), tenant=self.tenant)

    def test_full_slot_without_force_raises(self) -> None:
        self._fill_slot(time(10, 0), 5)  # capaciteit 5 -> vol
        with self.assertRaises(SlotFullError):
            update_pickup_slot(self.order, time(10, 0), tenant=self.tenant)
        self.order.refresh_from_db()
        self.assertIsNone(self.order.pickup_time_start)

    def test_full_slot_with_force_saves_and_audits(self) -> None:
        self._fill_slot(time(10, 0), 5)
        changed = update_pickup_slot(self.order, time(10, 0), tenant=self.tenant, force=True)
        self.assertTrue(changed)
        self.order.refresh_from_db()
        self.assertEqual(self.order.pickup_time_start, time(10, 0))
        forced = AuditLog.objects.filter(
            target_id=self.order.pk, action="pickup_slot_changed"
        ).first()
        self.assertIsNotNone(forced)
        assert forced is not None
        self.assertTrue(forced.field_changes.get("forced"))

    def test_no_mail_on_slot_change(self) -> None:
        """Besluit 3a: een slot-wijziging stuurt GEEN aparte mail."""
        mail.outbox.clear()
        update_pickup_slot(self.order, time(10, 0), tenant=self.tenant)
        self.assertEqual(len(mail.outbox), 0)


class PickupEditViewTests(_SlotEditBase):
    """POST-handler op orders:detail + het opties-fragment."""

    def _detail_url(self) -> str:
        return reverse("orders:detail", kwargs={"order_id": self.order.id})

    def _fragment_url(self) -> str:
        return reverse("orders:pickup_slot_options", kwargs={"order_id": self.order.id})

    def test_post_assigns_slot(self) -> None:
        resp = self.client.post(
            self._detail_url(),
            {
                "pickup_date": MONDAY.isoformat(),
                "pickup_location": str(self.location.id),
                "pickup_time_start": "10:00",
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.order.refresh_from_db()
        self.assertEqual(self.order.pickup_time_start, time(10, 0))

    def test_post_geen_voorkeur_clears_slot(self) -> None:
        self.order.pickup_time_start = time(10, 0)
        self.order.save(update_fields=["pickup_time_start"])
        resp = self.client.post(
            self._detail_url(),
            {
                "pickup_date": MONDAY.isoformat(),
                "pickup_location": str(self.location.id),
                "pickup_time_start": "",
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.order.refresh_from_db()
        self.assertIsNone(self.order.pickup_time_start)

    def test_post_full_slot_without_force_blocked(self) -> None:
        self._fill_slot(time(10, 0), 5)
        resp = self.client.post(
            self._detail_url(),
            {
                "pickup_date": MONDAY.isoformat(),
                "pickup_location": str(self.location.id),
                "pickup_time_start": "10:00",
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.order.refresh_from_db()
        self.assertIsNone(self.order.pickup_time_start)  # niet opgeslagen

    def test_post_full_slot_with_force_saves(self) -> None:
        self._fill_slot(time(10, 0), 5)
        resp = self.client.post(
            self._detail_url(),
            {
                "pickup_date": MONDAY.isoformat(),
                "pickup_location": str(self.location.id),
                "pickup_time_start": "10:00",
                "force_capacity_override": "true",
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.order.refresh_from_db()
        self.assertEqual(self.order.pickup_time_start, time(10, 0))

    def test_fragment_returns_only_select(self) -> None:
        resp = self.client.get(
            self._fragment_url(),
            {"location_id": str(self.location.id), "date": MONDAY.isoformat()},
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn('name="pickup_time_start"', body)
        self.assertIn("09:00", body)
        self.assertIn("10:00", body)
        # Geen volledige pagina: geen breadcrumb/paginakop.
        self.assertNotIn("breadcrumbs", body)
        self.assertNotIn("<html", body)


class PickupSlotTenantIsolationTests(TwoTenantTestCase):
    """Tenant A mag tenant B's order niet bewerken of fragment-bekijken (404)."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.time_slots_enabled = True
        self.tenant.save(update_fields=["time_slots_enabled"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel A", time_slots_enabled=True, is_active=True
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("5.00"),
            pickup_date=MONDAY,
            pickup_location=self.location,
        )

    def test_other_tenant_post_404(self) -> None:
        url = reverse("orders:detail", kwargs={"order_id": self.order.id})
        resp = self.other_client.post(
            url,
            {"pickup_time_start": "10:00", "pickup_date": MONDAY.isoformat()},
            HTTP_HOST=self.OTHER_DOMAIN,
        )
        self.assertEqual(resp.status_code, 404)

    def test_other_tenant_fragment_404(self) -> None:
        url = reverse("orders:pickup_slot_options", kwargs={"order_id": self.order.id})
        resp = self.other_client.get(
            url,
            {"location_id": str(self.location.id), "date": MONDAY.isoformat()},
            HTTP_HOST=self.OTHER_DOMAIN,
        )
        self.assertEqual(resp.status_code, 404)

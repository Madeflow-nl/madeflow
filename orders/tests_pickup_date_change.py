"""
Tests for update_pickup_date service function.

Covers: production_date recalculation, baking reminder reset,
email dispatch with atomic guard, demo tenant skipping, return values.
"""

from __future__ import annotations

from datetime import date, time, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.urls import reverse
from django.utils import timezone

from core.models import ActorType
from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine, PickupLocation
from orders.services.order_edit import (
    OrderEditNotAllowed,
    OrderEditService,
    update_pickup_date,
)
from products.models import Product, ProductPrice


class UpdatePickupDateTests(MadeFlowTestCase):
    """Tests for update_pickup_date service."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.production_lead_days = 1
        self.tenant.is_demo = False
        self.tenant.save(update_fields=["production_lead_days", "is_demo"])

        self.location = PickupLocation.objects.create(
            name="Winkel",
            type="shop",
            is_active=True,
            tenant=self.tenant,
        )
        self.pickup_date = date.today() + timedelta(days=3)
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=self.pickup_date,
            production_date=self.pickup_date - timedelta(days=1),
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("0.00"),
            fulfilment_type="pickup",
        )

    # --- Production date recalculation ---

    def test_pickup_date_change_recalculates_production_date(self) -> None:
        new_date = date.today() + timedelta(days=7)
        with patch("notifications.services.send_pickup_date_changed"):
            update_pickup_date(self.order, new_date, tenant=self.tenant)

        self.order.refresh_from_db()
        expected_production = new_date - timedelta(days=self.tenant.production_lead_days)
        self.assertEqual(self.order.pickup_date, new_date)
        self.assertEqual(self.order.production_date, expected_production)

    def test_delivery_order_updates_delivery_date_and_production_date(self) -> None:
        """Bezorg-order: delivery_date wijzigt, pickup_date blijft onaangeroerd."""
        self.order.fulfilment_type = "delivery"
        self.order.delivery_date = date.today() + timedelta(days=3)
        self.order.save(update_fields=["fulfilment_type", "delivery_date"])
        original_pickup = self.order.pickup_date

        new_date = date.today() + timedelta(days=7)
        with patch("notifications.services.send_pickup_date_changed"):
            update_pickup_date(self.order, new_date, tenant=self.tenant)

        self.order.refresh_from_db()
        expected_production = new_date - timedelta(days=self.tenant.production_lead_days)
        self.assertEqual(self.order.delivery_date, new_date)
        self.assertEqual(self.order.production_date, expected_production)
        self.assertEqual(self.order.pickup_date, original_pickup)

    def test_delivery_order_unchanged_date_returns_false(self) -> None:
        """Zelfde bezorgdatum opnieuw opslaan is een no-op (geen mail, False)."""
        target = date.today() + timedelta(days=3)
        self.order.fulfilment_type = "delivery"
        self.order.delivery_date = target
        self.order.save(update_fields=["fulfilment_type", "delivery_date"])

        with patch("notifications.services.send_pickup_date_changed") as mock_send:
            result = update_pickup_date(self.order, target, tenant=self.tenant)

        self.assertFalse(result)
        mock_send.assert_not_called()

    def test_delivery_order_audit_logs_delivery_date_field(self) -> None:
        """Audit-log van een bezorg-datumwijziging draagt de delivery_date-key."""
        from core.models import AuditLog

        old = date.today() + timedelta(days=3)
        self.order.fulfilment_type = "delivery"
        self.order.delivery_date = old
        self.order.save(update_fields=["fulfilment_type", "delivery_date"])

        new_date = date.today() + timedelta(days=7)
        with patch("notifications.services.send_pickup_date_changed"):
            update_pickup_date(self.order, new_date, tenant=self.tenant)

        entry = AuditLog.objects.filter(action="pickup_date_changed").latest("id")
        self.assertIn("delivery_date", entry.field_changes)
        self.assertEqual(entry.field_changes["delivery_date"]["old"], old.isoformat())
        self.assertEqual(entry.field_changes["delivery_date"]["new"], new_date.isoformat())

    def test_counter_order_recalculates_production_date(self) -> None:
        self.order.fulfilment_type = "counter"
        self.order.save(update_fields=["fulfilment_type"])

        new_date = date.today() + timedelta(days=5)
        with patch("notifications.services.send_pickup_date_changed"):
            update_pickup_date(self.order, new_date, tenant=self.tenant)

        self.order.refresh_from_db()
        expected_production = new_date - timedelta(days=self.tenant.production_lead_days)
        self.assertEqual(self.order.production_date, expected_production)

    # --- Baking reminder reset ---

    def test_baking_reminder_reset_on_date_change(self) -> None:
        self.order.baking_reminder_sent_at = timezone.now()
        self.order.save(update_fields=["baking_reminder_sent_at"])

        new_date = date.today() + timedelta(days=7)
        with patch("notifications.services.send_pickup_date_changed"):
            update_pickup_date(self.order, new_date, tenant=self.tenant)

        self.order.refresh_from_db()
        self.assertIsNone(self.order.baking_reminder_sent_at)

    # --- Email ---

    @patch("notifications.services.send_pickup_date_changed")
    def test_email_sent_on_date_change(self, mock_send: MagicMock) -> None:
        old_date = self.order.pickup_date
        new_date = date.today() + timedelta(days=7)
        with self.captureOnCommitCallbacks(execute=True):
            update_pickup_date(self.order, new_date, tenant=self.tenant)

        mock_send.assert_called_once_with(self.order, old_date=old_date)

    @patch("notifications.services.send_pickup_date_changed")
    def test_no_email_when_date_unchanged(self, mock_send: MagicMock) -> None:
        result = update_pickup_date(self.order, self.pickup_date, tenant=self.tenant)

        self.assertFalse(result)
        mock_send.assert_not_called()

    @patch("notifications.services.send_pickup_date_changed")
    def test_no_email_for_demo_tenant(self, mock_send: MagicMock) -> None:
        self.tenant.is_demo = True
        self.tenant.save(update_fields=["is_demo"])

        new_date = date.today() + timedelta(days=7)
        update_pickup_date(self.order, new_date, tenant=self.tenant)

        mock_send.assert_not_called()  # But production_date should still be recalculated
        self.order.refresh_from_db()
        expected_production = new_date - timedelta(days=self.tenant.production_lead_days)
        self.assertEqual(self.order.production_date, expected_production)

    # --- Atomic guard ---

    @patch("notifications.services.send_pickup_date_changed")
    def test_atomic_guard_prevents_duplicate_email(self, mock_send: MagicMock) -> None:
        """Simulate concurrent call: atomic UPDATE returns 0, so email is skipped."""
        new_date = date.today() + timedelta(days=7)

        # Patch the queryset update to return 0 (simulating a concurrent process
        # that already claimed the atomic guard between save and filter/update).
        with patch.object(Order.objects.filter().__class__, "update", return_value=0):
            update_pickup_date(self.order, new_date, tenant=self.tenant)

        # Email should NOT be sent (guard prevents duplicate)
        mock_send.assert_not_called()  # But pickup_date should still be updated in the save() call
        self.assertEqual(self.order.pickup_date, new_date)

    # --- Return values ---

    def test_returns_true_when_changed(self) -> None:
        new_date = date.today() + timedelta(days=7)
        with patch("notifications.services.send_pickup_date_changed"):
            result = update_pickup_date(self.order, new_date, tenant=self.tenant)

        self.assertTrue(result)

    def test_returns_false_when_unchanged(self) -> None:
        result = update_pickup_date(self.order, self.pickup_date, tenant=self.tenant)

        self.assertFalse(result)

    @patch("notifications.services.send_pickup_date_changed")
    def test_send_customer_mail_false_skips_email(self, mock_send: MagicMock) -> None:
        """send_customer_mail=False slaat de mail over maar wijzigt + logt wel."""
        new_date = date.today() + timedelta(days=7)
        changed = update_pickup_date(
            self.order, new_date, tenant=self.tenant, send_customer_mail=False
        )
        self.assertTrue(changed)
        mock_send.assert_not_called()
        self.order.refresh_from_db()
        self.assertEqual(self.order.pickup_date, new_date)
        self.assertIsNone(self.order.pickup_date_changed_sent_at)

    # --- Gesloten dag (sluiting/feestdag via blokkerende Announcement) ---

    def test_closed_day_raises_and_does_not_change(self) -> None:
        """Vangnet: wijzigen naar een gesloten dag wordt fail-closed geweigerd."""
        from announcements.models import Announcement

        new_date = date.today() + timedelta(days=7)
        Announcement.objects.create(
            tenant=self.tenant,
            title="Sluiting",
            body="Vakantie",
            start_date=new_date,
            end_date=new_date,
            is_active=True,
            blocks_orders=True,
        )
        with self.assertRaises(OrderEditNotAllowed) as ctx:
            with patch("notifications.services.send_pickup_date_changed"):
                update_pickup_date(self.order, new_date, tenant=self.tenant)
        self.assertIn("gesloten", str(ctx.exception).lower())
        self.order.refresh_from_db()
        self.assertEqual(self.order.pickup_date, self.pickup_date)  # niet verschoven

    def test_open_day_not_blocked_by_unrelated_closure(self) -> None:
        """Een sluiting op een ANDERE datum blokkeert de wijziging niet."""
        from announcements.models import Announcement

        new_date = date.today() + timedelta(days=7)
        Announcement.objects.create(
            tenant=self.tenant,
            title="Sluiting",
            body="Vakantie",
            start_date=new_date + timedelta(days=1),
            end_date=new_date + timedelta(days=2),
            is_active=True,
            blocks_orders=True,
        )
        with patch("notifications.services.send_pickup_date_changed"):
            changed = update_pickup_date(self.order, new_date, tenant=self.tenant)
        self.assertTrue(changed)
        self.order.refresh_from_db()
        self.assertEqual(self.order.pickup_date, new_date)

    def test_non_blocking_announcement_does_not_block(self) -> None:
        """Een Announcement zonder blocks_orders is geen sluiting; wijziging mag door."""
        from announcements.models import Announcement

        new_date = date.today() + timedelta(days=7)
        Announcement.objects.create(
            tenant=self.tenant,
            title="Mededeling",
            body="Let op: drukke periode",
            start_date=new_date,
            end_date=new_date,
            is_active=True,
            blocks_orders=False,
            show_on_website=True,
        )
        with patch("notifications.services.send_pickup_date_changed"):
            changed = update_pickup_date(self.order, new_date, tenant=self.tenant)
        self.assertTrue(changed)
        self.order.refresh_from_db()
        self.assertEqual(self.order.pickup_date, new_date)


class PickupDateChangeViewErrorTests(MadeFlowTestCase):
    """De POST-handler op orders:detail vangt fouten uit update_pickup_date.

    Regressie-guard: een geweigerde datum-wijziging (niet-bewerkbare order of
    onvoldoende capaciteit op de nieuwe datum) moet een nette redirect met
    foutmelding geven, geen 500 ("Er ging iets mis").
    """

    def setUp(self) -> None:
        super().setUp()
        self.tenant.is_demo = False
        self.tenant.save(update_fields=["is_demo"])
        self.location = PickupLocation.objects.create(
            name="Winkel", type="shop", is_active=True, tenant=self.tenant
        )
        self.tomorrow = timezone.localdate() + timedelta(days=1)
        self.day_after = timezone.localdate() + timedelta(days=2)

        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR001",
            is_active=True,
            vat_category=self.vat_laag,
            daily_capacity=20,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.50")
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=self.tomorrow,
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("17.50"),
            fulfilment_type="pickup",
        )
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=5,
            unit_price=Decimal("3.50"),
            total_price=Decimal("17.50"),
            total_tax=Decimal("1.58"),
            tax_rate=Decimal("0.0900"),
        )

    def _detail_url(self) -> str:
        return reverse("orders:detail", kwargs={"order_id": self.order.id})

    def _make_other_order(self, qty: int, pickup_date: date) -> None:
        from customers.models import Customer

        other = Customer.objects.create(
            tenant=self.tenant,
            name=f"Other {qty}",
            email=f"other{qty}@example.com",
            price_category=self.price_category,
        )
        order = Order.objects.create(
            tenant=self.tenant,
            customer=other,
            pickup_date=pickup_date,
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal(str(qty * 3.5)),
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=qty,
            unit_price=Decimal("3.50"),
            total_price=Decimal(str(qty * 3.5)),
            total_tax=Decimal("0.32"),
            tax_rate=Decimal("0.0900"),
        )

    def test_capacity_full_on_new_date_redirects_not_500(self) -> None:
        # day_after vol op 18/20; eigen 5 broden passen niet meer (nog 2 vrij).
        self._make_other_order(18, pickup_date=self.day_after)

        resp = self.client.post(
            self._detail_url(),
            {
                "pickup_date": self.day_after.isoformat(),
                "pickup_location": str(self.location.id),
            },
            follow=True,
        )

        self.assertEqual(resp.status_code, 200)  # gevolgde redirect, geen 500
        self.order.refresh_from_db()
        self.assertEqual(self.order.pickup_date, self.tomorrow)  # niet verschoven
        msgs = list(resp.context["messages"])
        self.assertTrue(any("Wijziging niet mogelijk" in str(m) for m in msgs))

    def test_non_editable_order_redirects_not_500(self) -> None:
        self.order.status = "completed"  # NON_EDITABLE_STATUSES
        self.order.save(update_fields=["status"])

        resp = self.client.post(
            self._detail_url(),
            {
                "pickup_date": self.day_after.isoformat(),
                "pickup_location": str(self.location.id),
            },
        )

        self.assertEqual(resp.status_code, 302)
        self.order.refresh_from_db()
        self.assertEqual(self.order.pickup_date, self.tomorrow)  # niet verschoven

    def test_toast_mentions_mail_when_notified(self) -> None:
        """notify_customer=true: mail verstuurd + toast vermeldt het."""
        with (
            patch("notifications.services.send_pickup_date_changed") as mock_send,
            self.captureOnCommitCallbacks(execute=True),
        ):
            resp = self.client.post(
                self._detail_url(),
                {
                    "pickup_date": self.day_after.isoformat(),
                    "pickup_location": str(self.location.id),
                    "notify_customer": "true",
                },
                follow=True,
            )
        mock_send.assert_called_once()
        msgs = [str(m) for m in resp.context["messages"]]
        self.assertTrue(any("per mail" in m for m in msgs), msgs)

    def test_closed_day_does_not_half_save(self) -> None:
        """Datum naar een gesloten dag wordt geweigerd vóór opslaan (geen halve save)."""
        self.location.open_days = [self.tomorrow.isoweekday()]
        self.location.save(update_fields=["open_days"])
        resp = self.client.post(
            self._detail_url(),
            {
                "pickup_date": self.day_after.isoformat(),
                "pickup_location": str(self.location.id),
            },
            follow=True,
        )
        self.order.refresh_from_db()
        self.assertEqual(self.order.pickup_date, self.tomorrow)  # NIET verschoven
        msgs = [str(m) for m in resp.context["messages"]]
        self.assertTrue(any("gesloten" in m.lower() for m in msgs), msgs)

    def test_closure_announcement_day_does_not_half_save(self) -> None:
        """Datum op een sluiting/feestdag (Announcement) wordt geweigerd, geen halve save."""
        from announcements.models import Announcement

        Announcement.objects.create(
            tenant=self.tenant,
            title="Feestdag",
            body="Eerste Kerstdag",
            start_date=self.day_after,
            end_date=self.day_after,
            is_active=True,
            blocks_orders=True,
        )
        resp = self.client.post(
            self._detail_url(),
            {
                "pickup_date": self.day_after.isoformat(),
                "pickup_location": str(self.location.id),
            },
            follow=True,
        )
        self.order.refresh_from_db()
        self.assertEqual(self.order.pickup_date, self.tomorrow)  # NIET verschoven
        msgs = [str(m) for m in resp.context["messages"]]
        self.assertTrue(any("gesloten" in m.lower() for m in msgs), msgs)

    def test_toast_when_mail_suppressed(self) -> None:
        """notify_customer=false: geen mail + toast meldt dat geen mail ging."""
        with patch("notifications.services.send_pickup_date_changed") as mock_send:
            resp = self.client.post(
                self._detail_url(),
                {
                    "pickup_date": self.day_after.isoformat(),
                    "pickup_location": str(self.location.id),
                    "notify_customer": "false",
                },
                follow=True,
            )
        mock_send.assert_not_called()
        self.order.refresh_from_db()
        self.assertEqual(self.order.pickup_date, self.day_after)  # wel verschoven
        msgs = [str(m) for m in resp.context["messages"]]
        self.assertTrue(any("geen mail" in m.lower() for m in msgs), msgs)

    def test_delivery_order_post_updates_delivery_date(self) -> None:
        """Balie-POST op een bezorg-order verzet de bezorgdatum via hetzelfde veld."""
        self.order.fulfilment_type = "delivery"
        self.order.delivery_date = self.tomorrow
        self.order.save(update_fields=["fulfilment_type", "delivery_date"])
        original_pickup = self.order.pickup_date

        with patch("notifications.services.send_pickup_date_changed"):
            resp = self.client.post(
                self._detail_url(),
                {
                    "pickup_date": self.day_after.isoformat(),
                    "notify_customer": "true",
                },
                follow=True,
            )

        self.assertEqual(resp.status_code, 200)
        self.order.refresh_from_db()
        self.assertEqual(self.order.delivery_date, self.day_after)
        self.assertEqual(self.order.pickup_date, original_pickup)  # onaangeroerd
        msgs = [str(m) for m in resp.context["messages"]]
        self.assertTrue(any("Bezorggegevens bijgewerkt" in m for m in msgs), msgs)

    def test_delivery_order_capacity_full_redirects_not_500(self) -> None:
        """Bezorg-order naar een volle dag: nette foutmelding, datum blijft staan."""
        self.order.fulfilment_type = "delivery"
        self.order.delivery_date = self.tomorrow
        self.order.save(update_fields=["fulfilment_type", "delivery_date"])
        self._make_other_order(18, pickup_date=self.day_after)

        resp = self.client.post(
            self._detail_url(),
            {"pickup_date": self.day_after.isoformat()},
            follow=True,
        )

        self.assertEqual(resp.status_code, 200)
        self.order.refresh_from_db()
        self.assertEqual(self.order.delivery_date, self.tomorrow)  # niet verschoven
        msgs = list(resp.context["messages"])
        self.assertTrue(any("Wijziging niet mogelijk" in str(m) for m in msgs))


class PickupDateCutoffExemptTests(MadeFlowTestCase):
    """Balie mag een afhaaldatum verzetten ook na de bestel-cutoff.

    De cutoff is een rem op klant-self-service (`can_edit`), niet op de balie.
    Parallel aan `tests_order_edit_cutoff_exempt.py` voor regel-edits. De
    klant-API (`actor_type=CUSTOMER`, cutoff_exempt=False) blijft cutoff-gebonden.
    """

    def setUp(self) -> None:
        super().setUp()
        # Actieve cutoff: pickup van morgen ligt vóór de vroegst-bestelbare
        # datum (vandaag + 2), dus cutoff is verstreken ongeacht het tijdstip.
        self.tenant.cutoff_time = time(18, 0)
        self.tenant.order_cutoff_days = 2
        self.tenant.is_demo = False
        self.tenant.save(update_fields=["cutoff_time", "order_cutoff_days", "is_demo"])
        self.location = PickupLocation.objects.create(
            name="Winkel", type="shop", is_active=True, tenant=self.tenant
        )
        self.tomorrow = timezone.localdate() + timedelta(days=1)
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=self.tomorrow,  # vóór de cutoff-grens -> can_edit dicht
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("0.00"),
            fulfilment_type="pickup",
        )

    # --- Predicate-laag ---

    def test_can_edit_false_past_cutoff_customer_path(self) -> None:
        """Contrast: het klant-pad (`can_edit`) blijft dicht na cutoff."""
        self.assertFalse(OrderEditService.can_edit(self.order))

    def test_can_edit_true_with_cutoff_exempt(self) -> None:
        """Kernfix: balie-pad negeert de cutoff."""
        self.assertTrue(OrderEditService.can_edit(self.order, cutoff_exempt=True))

    def test_pending_modification_still_blocks_cutoff_exempt(self) -> None:
        """Lopende Mollie-bijbetaling blokkeert ook op het cutoff-exempte pad."""
        self.order.pending_payment_id = "tr_TEST"
        self.order.pending_modification_data = {"lines": []}
        self.order.pending_modification_expires_at = timezone.now() + timedelta(minutes=15)
        self.order.save(
            update_fields=[
                "pending_payment_id",
                "pending_modification_data",
                "pending_modification_expires_at",
            ]
        )
        self.assertFalse(OrderEditService.can_edit(self.order, cutoff_exempt=True))

    # --- Service-laag ---

    def test_service_without_cutoff_exempt_raises_past_cutoff(self) -> None:
        """Klant-default (cutoff_exempt=False) blijft weigeren na cutoff."""
        new_date = timezone.localdate() + timedelta(days=5)
        with self.assertRaises(OrderEditNotAllowed):
            update_pickup_date(
                self.order, new_date, tenant=self.tenant, actor_type=ActorType.CUSTOMER
            )

    def test_service_with_cutoff_exempt_succeeds_past_cutoff(self) -> None:
        """Balie-pad: cutoff_exempt=True laat de wijziging door."""
        new_date = timezone.localdate() + timedelta(days=5)
        with patch("notifications.services.send_pickup_date_changed"):
            changed = update_pickup_date(
                self.order, new_date, tenant=self.tenant, cutoff_exempt=True
            )
        self.assertTrue(changed)
        self.order.refresh_from_db()
        self.assertEqual(self.order.pickup_date, new_date)

    # --- View-integratie (balie POST) ---

    def test_backoffice_post_moves_date_past_cutoff(self) -> None:
        """De orderdetail-POST verzet de datum ook met verstreken cutoff."""
        new_date = timezone.localdate() + timedelta(days=5)
        with patch("notifications.services.send_pickup_date_changed"):
            resp = self.client.post(
                reverse("orders:detail", kwargs={"order_id": self.order.id}),
                {
                    "pickup_date": new_date.isoformat(),
                    "pickup_location": str(self.location.id),
                },
            )
        self.assertEqual(resp.status_code, 302)
        self.order.refresh_from_db()
        self.assertEqual(self.order.pickup_date, new_date)

    def test_backoffice_post_audits_as_staff(self) -> None:
        """De balie-wijziging staat op naam van de medewerker (niet SYSTEM)."""
        from core.models.audit_log import AuditLog

        new_date = timezone.localdate() + timedelta(days=5)
        with patch("notifications.services.send_pickup_date_changed"):
            self.client.post(
                reverse("orders:detail", kwargs={"order_id": self.order.id}),
                {
                    "pickup_date": new_date.isoformat(),
                    "pickup_location": str(self.location.id),
                },
            )
        entry = AuditLog.objects.filter(
            target_id=self.order.id, action="pickup_date_changed"
        ).first()
        self.assertIsNotNone(entry)
        assert entry is not None
        self.assertEqual(entry.actor_type, "staff")
        self.assertEqual(entry.actor_user, self.user)

    def test_logs_tab_shows_date_change(self) -> None:
        """De Logs-tab toont de afhaaldatum-wijziging (Wijzigingshistorie)."""
        new_date = timezone.localdate() + timedelta(days=5)
        with patch("notifications.services.send_pickup_date_changed"):
            self.client.post(
                reverse("orders:detail", kwargs={"order_id": self.order.id}),
                {
                    "pickup_date": new_date.isoformat(),
                    "pickup_location": str(self.location.id),
                },
            )
        resp = self.client.get(reverse("orders:detail", kwargs={"order_id": self.order.id}))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Wijzigingshistorie")
        self.assertContains(resp, "Afhaaldatum:")

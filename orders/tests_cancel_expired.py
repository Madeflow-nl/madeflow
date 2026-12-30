"""Tests for cancel_expired_orders management command."""

from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal
from io import StringIO
from typing import Any
from unittest.mock import patch

from django.core import mail
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from core.models import Tenant
from customers.models import Customer
from orders.models import Order, PickupLocation
from orders.services.order_status import OrderStatusService
from payments.models import Payment


class CancelExpiredOrdersTests(TestCase):
    """Tests for the cancel_expired_orders command."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Test", email="test@test.nl"
        )
        self.location = PickupLocation.objects.create(
            name="Winkel", type="shop", is_active=True, tenant=self.tenant
        )
        tenant = self.tenant
        tenant.order_expiry_days = 3
        tenant.save()

    def _create_order(
        self, status: str = "pending", days_ago: int = 0, created_via: str = "backoffice"
    ) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=status,
            created_via=created_via,
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            pickup_date=timezone.localdate(),
            pickup_location=self.location,
        )
        if days_ago > 0:
            Order.objects.filter(pk=order.pk).update(
                created_at=timezone.now() - timedelta(days=days_ago)
            )
            order.refresh_from_db()
        return order

    def test_cancels_expired_pending_orders(self) -> None:
        """Orders pending longer than expiry_days are cancelled."""
        old_order = self._create_order(status="pending", days_ago=5)
        call_command("cancel_expired_orders", stdout=StringIO())
        old_order.refresh_from_db()
        self.assertEqual(old_order.status, "cancelled")

    def test_keeps_recent_pending_orders(self) -> None:
        """Orders pending shorter than expiry_days are kept."""
        recent_order = self._create_order(status="pending", days_ago=1)
        call_command("cancel_expired_orders", stdout=StringIO())
        recent_order.refresh_from_db()
        self.assertEqual(recent_order.status, "pending")

    def test_ignores_non_pending_orders(self) -> None:
        """Processing orders are not affected, even if old."""
        processing_order = self._create_order(status="processing", days_ago=10)
        call_command("cancel_expired_orders", stdout=StringIO())
        processing_order.refresh_from_db()
        self.assertEqual(processing_order.status, "processing")

    def test_dry_run_does_not_cancel(self) -> None:
        """Dry run reports but does not cancel."""
        old_order = self._create_order(status="pending", days_ago=5)
        out = StringIO()
        call_command("cancel_expired_orders", "--dry-run", stdout=out)
        old_order.refresh_from_db()
        self.assertEqual(old_order.status, "pending")
        self.assertIn("DRY RUN", out.getvalue())

    def test_respects_tenant_expiry_days(self) -> None:
        """Uses tenant.order_expiry_days as threshold."""
        tenant = Tenant.load()
        tenant.order_expiry_days = 7
        tenant.save()

        order_5_days = self._create_order(status="pending", days_ago=5)
        order_10_days = self._create_order(status="pending", days_ago=10)

        call_command("cancel_expired_orders", stdout=StringIO())

        order_5_days.refresh_from_db()
        order_10_days.refresh_from_db()
        self.assertEqual(order_5_days.status, "pending")  # 5 < 7, kept
        self.assertEqual(order_10_days.status, "cancelled")  # 10 > 7, cancelled


class CancelExpiredFailedWebshopTests(CancelExpiredOrdersTests):
    """Mislukte webshoporders na de termijn: geannuleerd, zonder mail (checkout-post punt 5)."""

    def test_oude_mislukte_webshoporder_geannuleerd_zonder_mail(self) -> None:
        order = self._create_order(status="failed", days_ago=5, created_via="webshop")
        call_command("cancel_expired_orders", stdout=StringIO())
        order.refresh_from_db()
        self.assertEqual(order.status, "cancelled")
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(
            list(order.status_logs.order_by("pk").values_list("new_status", flat=True))[-2:],
            ["pending", "cancelled"],
        )

    def test_recente_mislukte_webshoporder_blijft(self) -> None:
        order = self._create_order(status="failed", days_ago=1, created_via="webshop")
        call_command("cancel_expired_orders", stdout=StringIO())
        order.refresh_from_db()
        self.assertEqual(order.status, "failed")

    def test_mislukte_kassa_of_backoffice_order_blijft(self) -> None:
        for via in ("kassa", "backoffice"):
            with self.subTest(via=via):
                order = self._create_order(status="failed", days_ago=10, created_via=via)
                call_command("cancel_expired_orders", stdout=StringIO())
                order.refresh_from_db()
                self.assertEqual(order.status, "failed")

    def test_mislukt_met_lopende_betaling_blijft(self) -> None:
        order = self._create_order(status="failed", days_ago=5, created_via="webshop")
        Payment.objects.create(order=order, amount=Decimal("10.00"), status="pending")
        call_command("cancel_expired_orders", stdout=StringIO())
        order.refresh_from_db()
        self.assertEqual(order.status, "failed")

    def test_oude_webshoporder_zonder_herkomst_geannuleerd(self) -> None:
        """Van voor created_via: leeg, met tracking-token en online betalen."""
        order = self._create_order(status="failed", days_ago=5, created_via="")
        Order.objects.filter(pk=order.pk).update(tracking_token=uuid.uuid4())
        zonder_token = self._create_order(status="failed", days_ago=5, created_via="")
        Order.objects.filter(pk=zonder_token.pk).update(tracking_token=None)
        call_command("cancel_expired_orders", stdout=StringIO())
        order.refresh_from_db()
        zonder_token.refresh_from_db()
        self.assertEqual((order.status, zonder_token.status), ("cancelled", "failed"))

    def test_annulering_faalt_order_blijft_failed(self) -> None:
        order = self._create_order(status="failed", days_ago=5, created_via="webshop")
        echte = OrderStatusService.transition

        def faal_bij_annuleren(svc: OrderStatusService, o: Order, nieuw: str, **kw: Any) -> Order:
            if nieuw == "cancelled":
                raise ValueError("productiebatch vergrendeld")
            return echte(svc, o, nieuw, **kw)

        with patch.object(OrderStatusService, "transition", faal_bij_annuleren):
            call_command("cancel_expired_orders", stdout=StringIO())
        order.refresh_from_db()
        self.assertEqual(order.status, "failed")


class CancelExpiredMetGeldTests(CancelExpiredOrdersTests):
    """Geld op een verlopen bestelling verdwijnt niet stil (koude blik golf A, should)."""

    def _alerts(self, order: Order) -> int:
        from alerts.models import Alert

        return Alert.objects.filter(
            tenant=self.tenant,
            alert_type="payment_without_order_activation",
            related_object_id=order.pk,
        ).count()

    def test_alleen_bijbetaling_betaald_geeft_alert(self) -> None:
        order = self._create_order(status="pending", days_ago=5)
        Payment.objects.create(
            order=order,
            mollie_payment_id="tr_mod",
            amount=Decimal("4.00"),
            status="paid",
            purpose=Payment.PURPOSE_MODIFICATION,
        )
        call_command("cancel_expired_orders", stdout=StringIO())
        order.refresh_from_db()
        self.assertEqual(order.status, "cancelled")
        self.assertEqual(self._alerts(order), 1)

    def test_zonder_geld_geen_alert(self) -> None:
        order = self._create_order(status="pending", days_ago=5)
        call_command("cancel_expired_orders", stdout=StringIO())
        self.assertEqual(self._alerts(order), 0)


class AlertIfMoneyOnCancelledFaalveiligTests(CancelExpiredOrdersTests):
    def test_fout_in_alert_stopt_de_run_niet(self) -> None:
        eerste = self._create_order(status="pending", days_ago=5)
        tweede = self._create_order(status="pending", days_ago=5)
        Payment.objects.create(
            order=eerste,
            mollie_payment_id="tr_x",
            amount=Decimal("4.00"),
            status="paid",
            purpose=Payment.PURPOSE_MODIFICATION,
        )
        with patch(
            "alerts.services.AlertService.create_payment_without_activation_alert",
            side_effect=RuntimeError("boem"),
        ):
            call_command("cancel_expired_orders", stdout=StringIO())
        tweede.refresh_from_db()
        self.assertEqual(tweede.status, "cancelled")

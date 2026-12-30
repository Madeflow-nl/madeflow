"""Tests voor de in-app voltooi-herinnering-alert (de bel).

Toont bestellingen die klaar staan maar waarvan de dag voorbij is en die nog niet
op "voltooid" staan (elke betaalwijze sinds 20 dec 2026). Zelfde create-or-dismiss-patroon als de sync-alert,
gevoed door dezelfde gedeelde count-service (geen drift met de bestellijst-balk).
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

from django.utils import timezone

from alerts.models import Alert
from alerts.services import AlertService
from core.test_base import TwoTenantTestCase
from orders.models import Order
from orders.services.pickup_reminder import count_for_tenant

if TYPE_CHECKING:
    from core.models import Tenant
    from customers.models import Customer

_ALERT_TYPE = "cod_pickup_overdue"


class CreateOrUpdatePickupOverdueAlertTests(TwoTenantTestCase):
    """Create-or-dismiss + geen-drift voor de voltooi-herinnering-alert."""

    def _open_alerts(self, tenant: Tenant) -> int:
        return Alert.objects.filter(tenant=tenant, alert_type=_ALERT_TYPE, is_read=False).count()

    def _cod_overdue_order(self, tenant: Tenant, customer: Customer) -> Order:
        return Order.objects.create(
            tenant=tenant,
            customer=customer,
            status="ready_pickup",
            order_date=timezone.now() - timedelta(days=2),
            pickup_date=timezone.localdate() - timedelta(days=1),
            total=Decimal("12.50"),
            payment_method="cod",
        )

    def test_alert_created_when_overdue(self) -> None:
        self._cod_overdue_order(self.tenant, self.customer)
        AlertService.create_or_update_pickup_overdue_alert(self.tenant)
        self.assertEqual(self._open_alerts(self.tenant), 1)

    def test_idempotent_single_alert(self) -> None:
        self._cod_overdue_order(self.tenant, self.customer)
        self._cod_overdue_order(self.tenant, self.customer)
        AlertService.create_or_update_pickup_overdue_alert(self.tenant)
        AlertService.create_or_update_pickup_overdue_alert(self.tenant)
        self.assertEqual(self._open_alerts(self.tenant), 1)

    def test_zero_dismisses_alert(self) -> None:
        order = self._cod_overdue_order(self.tenant, self.customer)
        AlertService.create_or_update_pickup_overdue_alert(self.tenant)
        self.assertEqual(self._open_alerts(self.tenant), 1)
        # Bestelling voltooid -> teller 0 -> alert opgeruimd.
        order.status = "completed"
        order.save(update_fields=["status"])
        AlertService.create_or_update_pickup_overdue_alert(self.tenant)
        self.assertEqual(self._open_alerts(self.tenant), 0)

    def test_no_drift_alert_count_equals_service_count(self) -> None:
        for _ in range(3):
            self._cod_overdue_order(self.tenant, self.customer)
        AlertService.create_or_update_pickup_overdue_alert(self.tenant)
        alert = Alert.objects.get(tenant=self.tenant, alert_type=_ALERT_TYPE, is_read=False)
        # Zelfde getal als de gedeelde bron (bestellijst-balk + sidebar).
        self.assertIn(str(count_for_tenant(self.tenant)), alert.title)
        self.assertEqual(count_for_tenant(self.tenant), 3)

    def test_titel_zegt_nog_op_klaar(self) -> None:
        self._cod_overdue_order(self.tenant, self.customer)
        AlertService.create_or_update_pickup_overdue_alert(self.tenant)
        alert = Alert.objects.get(tenant=self.tenant, alert_type=_ALERT_TYPE, is_read=False)
        self.assertEqual(alert.title, "1 bestelling staat nog op klaar")

    def test_link_to_filtered_list(self) -> None:
        self._cod_overdue_order(self.tenant, self.customer)
        AlertService.create_or_update_pickup_overdue_alert(self.tenant)
        alert = Alert.objects.get(tenant=self.tenant, alert_type=_ALERT_TYPE, is_read=False)
        self.assertEqual(alert.link, "/orders/?filter=cod_ready_overdue")

    def test_tenant_isolation(self) -> None:
        self._cod_overdue_order(self.tenant, self.customer)
        AlertService.create_or_update_pickup_overdue_alert(self.tenant)
        AlertService.create_or_update_pickup_overdue_alert(self.other_tenant)
        self.assertEqual(self._open_alerts(self.tenant), 1)
        self.assertEqual(self._open_alerts(self.other_tenant), 0)

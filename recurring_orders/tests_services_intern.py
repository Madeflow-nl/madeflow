"""Een interne bestelling (eigen verkooppunt) kan nooit een vaste bestelling worden.

Koude blik 18 dec 2026, punt 6: het scherm bood herhalen niet aan, maar een
handgemaakte POST naar de API wel. De generator maakte dan orders op retailprijs
zonder OrderNoRevenue, dus echte omzet. De service weigert nu, net als splitsen.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, OrderCreatedVia, PickupLocation
from recurring_orders.models import OrderSchedule
from recurring_orders.services.create import (
    INTERN_NIET_HERHALEN,
    ScheduleValidationError,
    create_schedule,
)


class InternNietHerhalenTests(FrozenTimeMixin, MadeFlowTestCase):
    def test_interne_bestelling_als_sjabloon_geweigerd(self) -> None:
        vandaag = timezone.localdate()
        punt = PickupLocation.objects.create(
            tenant=self.tenant, name="Markt Teststad", is_eigen_verkooppunt=True
        )
        sjabloon = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            pickup_date=vandaag + timedelta(days=1),
            pickup_location=punt,
            created_via=OrderCreatedVia.INTERN,
            payment_method="cod",
            total=Decimal("0.00"),
            total_tax=Decimal("0.00"),
        )
        with self.assertRaisesMessage(ScheduleValidationError, INTERN_NIET_HERHALEN):
            create_schedule(
                tenant=self.tenant,
                customer=self.customer,
                template_order=sjabloon,
                frequency="weekly",
                weekday_mask=[],
                interval_days=None,
                start_date=vandaag + timedelta(days=8),
                created_by_tenant=True,
            )
        self.assertFalse(OrderSchedule.objects.exists())

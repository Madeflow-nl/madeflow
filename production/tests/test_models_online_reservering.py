"""Modeltests voor de online reservering uit 'Vandaag nog te koop' (reserveer direct).

Alleen datavorm, defaults en de tenantgrens. Vastleggen, betalen en de kassa
volgen in eigen services. Zie ``docs/features/reserveer-direct.md``.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.utils import timezone

from core.models import Tenant
from core.test_base import TwoTenantTestCase
from customers.models import Customer
from orders.models import Order
from orders.models.order import OrderCreatedVia
from production.models import OnlineReservering, ReserveringUitkomst


class OnlineReserveringModelTests(TwoTenantTestCase):
    """Defaults, tenantgrens en de schakelaars per bakkerij."""

    def _order(self, tenant: Tenant, customer: Customer) -> Order:
        return Order.objects.create(
            tenant=tenant,
            customer=customer,
            status="pending",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("5.50"),
            total_tax=Decimal("0.45"),
            pickup_date=timezone.localdate(),
            created_via=OrderCreatedVia.VANDAAG_RESERVERING,
        )

    def test_nieuwe_reservering_staat_op_vastgelegd_en_ongezien(self) -> None:
        order = self._order(self.tenant, self.customer)
        reservering = OnlineReservering.objects.create(
            tenant=self.tenant,
            order=order,
            vast_tot=timezone.now() + timedelta(minutes=5),
        )
        self.assertEqual(reservering.uitkomst, ReserveringUitkomst.VASTGELEGD)
        self.assertIsNone(reservering.kassa_gezien_op)
        self.assertEqual(order.online_reservering, reservering)

    def test_order_van_andere_bakkerij_wordt_geweigerd(self) -> None:
        order_b = self._order(self.other_tenant, self.other_customer)
        reservering = OnlineReservering(
            tenant=self.tenant,
            order=order_b,
            vast_tot=timezone.now() + timedelta(minutes=5),
        )
        with self.assertRaises(ValidationError):
            reservering.clean()

    def test_reserveren_staat_standaard_uit_met_vijf_minuten(self) -> None:
        self.tenant.refresh_from_db()
        self.assertFalse(self.tenant.vandaag_reserveren)
        self.assertEqual(self.tenant.reserveer_minuten, 5)

    def test_vastlegtijd_buiten_grenzen_is_ongeldig(self) -> None:
        for minuten in (0, 31):
            self.tenant.reserveer_minuten = minuten
            with self.assertRaises(ValidationError):
                self.tenant.clean_fields(exclude=self._tenant_velden_behalve("reserveer_minuten"))

    def _tenant_velden_behalve(self, veld: str) -> list[str]:
        return [f.name for f in Tenant._meta.fields if f.name != veld]

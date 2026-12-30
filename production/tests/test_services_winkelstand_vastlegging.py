"""Winkelstand telt een lopende online reservering als gereserveerd (reserveer direct)."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from django.utils import timezone

from orders.models import Order
from production.models import OnlineReservering
from production.services.winkelstand import WinkelRegel, winkelstand
from products.tests.test_services_prepared_layer import _Base

ZATERDAG = date(2026, 5, 9)  # buiten de bereidingsgroep
NU = timezone.make_aware(datetime(2026, 5, 9, 12, 0))


class WinkelstandVastleggingTests(_Base):
    def _regel(self, tenant_id: int | None = None) -> WinkelRegel:
        tenant = self.other_tenant if tenant_id else self.tenant
        for regel in winkelstand(tenant, ZATERDAG, nu=NU):
            if regel.product_id == (tenant_id or self.brood.pk):
                return regel
        raise AssertionError("brood niet in de winkelstand")

    def _reserveer(self, aantal: int, *, minuten: int, order: Order | None = None) -> Order:
        order = order or self._bestel(ZATERDAG, aantal, status="pending")
        OnlineReservering.objects.create(
            tenant=order.tenant, order=order, vast_tot=NU + timedelta(minutes=minuten)
        )
        return order

    def test_lopende_vastlegging_telt_als_gereserveerd(self) -> None:
        self._extra(ZATERDAG, 6)
        self._reserveer(2, minuten=3)
        regel = self._regel()
        self.assertEqual((regel.gereserveerd, regel.vrij), (2, 4))

    def test_verlopen_vastlegging_telt_niet(self) -> None:
        self._extra(ZATERDAG, 6)
        self._reserveer(2, minuten=-1)
        self.assertEqual(self._regel().vrij, 6)

    def test_pending_zonder_vastlegging_telt_niet(self) -> None:
        self._extra(ZATERDAG, 6)
        self._bestel(ZATERDAG, 2, status="pending")
        self.assertEqual(self._regel().vrij, 6)

    def test_betaalde_reservering_telt_eenmaal_als_gereserveerd(self) -> None:
        self._extra(ZATERDAG, 6)
        order = self._reserveer(2, minuten=3)
        order.status = "processing"
        order.save(update_fields=["status"])
        self.assertEqual(self._regel().gereserveerd, 2)

    def test_vastlegging_van_andere_tenant_telt_niet(self) -> None:
        vreemd = self._product("Vreemd", self.other_tenant)
        self._extra(ZATERDAG, 5, vreemd)
        self._extra(ZATERDAG, 6)
        self._reserveer(
            2, minuten=3, order=self._bestel(ZATERDAG, 2, product=vreemd, status="pending")
        )
        self.assertEqual(self._regel().gereserveerd, 0)
        self.assertEqual(self._regel(vreemd.pk).gereserveerd, 2)

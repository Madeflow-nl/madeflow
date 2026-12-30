"""Tests voor de voltooi-herinnering count-service (pickup_reminder).

Telt bestellingen die klaar staan (`ready_pickup` of `ready_shipping`) maar waarvan
de afhaal- of bezorgdag voorbij is en die nog niet op "voltooid" staan, voor elke
betaalwijze (productowner, 20 dec 2026). Contante omzet en de factuur op rekening komen pas
bij `completed`, dus dit is het vangnet tegen vergeten afronden.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

from django.utils import timezone

from core.test_base import TwoTenantTestCase
from orders.models import Order
from orders.services.pickup_reminder import count_for_tenant

if TYPE_CHECKING:
    from core.models import Tenant
    from customers.models import Customer


class PickupReminderCountTests(TwoTenantTestCase):
    """`count_for_tenant` telt exact de klaar-statussen waarvan de dag voorbij is."""

    def setUp(self) -> None:
        super().setUp()
        self.today = timezone.localdate()
        self.yesterday = self.today - timedelta(days=1)
        self.tomorrow = self.today + timedelta(days=1)

    def _order(
        self,
        *,
        tenant: Tenant | None = None,
        customer: Customer | None = None,
        **kwargs: object,
    ) -> Order:
        defaults: dict[str, object] = {
            "tenant": tenant or self.tenant,
            "customer": customer or self.customer,
            "status": "ready_pickup",
            "order_date": timezone.now(),
            "pickup_date": self.yesterday,
            "total": Decimal("7.63"),
            "payment_method": "cod",
        }
        defaults.update(kwargs)
        return Order.objects.create(**defaults)

    def test_cod_ready_pickup_overdue_counts(self) -> None:
        self._order()
        assert count_for_tenant(self.tenant) == 1

    def test_cod_completed_does_not_count(self) -> None:
        self._order(status="completed")
        assert count_for_tenant(self.tenant) == 0

    def test_cod_ready_pickup_today_does_not_count(self) -> None:
        # Afhaaldag = vandaag: pas "te laat" vanaf morgen (effective_date < today).
        self._order(pickup_date=self.today)
        assert count_for_tenant(self.tenant) == 0

    def test_cod_ready_pickup_future_does_not_count(self) -> None:
        self._order(pickup_date=self.tomorrow)
        assert count_for_tenant(self.tenant) == 0

    def test_elke_betaalwijze_telt(self) -> None:
        # De productowner, 20 dec 2026: niet alleen contant; op rekening mist anders de factuur.
        for methode in ("mollie", "on_account", "pin", "bitcoin"):
            self._order(payment_method=methode)
        assert count_for_tenant(self.tenant) == 4

    def test_klaar_voor_verzending_telt(self) -> None:
        self._order(status="ready_shipping", pickup_date=None, delivery_date=self.yesterday)
        assert count_for_tenant(self.tenant) == 1

    def test_klaar_voor_verzending_vandaag_telt_nog_niet(self) -> None:
        self._order(status="ready_shipping", pickup_date=None, delivery_date=self.today)
        assert count_for_tenant(self.tenant) == 0

    def test_in_behandeling_telt_niet(self) -> None:
        self._order(status="processing")
        assert count_for_tenant(self.tenant) == 0

    def test_interne_bestelling_telt_niet(self) -> None:
        self._order(created_via="intern")
        assert count_for_tenant(self.tenant) == 0

    def test_pakket_met_label_via_koppeling_telt_niet(self) -> None:
        from integrations.models import VervoerderKoppeling, Zending

        order = self._order(
            status="ready_shipping",
            pickup_date=None,
            delivery_date=self.yesterday,
            shipping_method="pakket",
        )
        koppeling = VervoerderKoppeling.objects.create(tenant=self.tenant, provider="nep")
        Zending.objects.create(
            tenant=self.tenant, order=order, koppeling=koppeling, soort="pakket", referentie="x"
        )
        # Zonder koppeling (zelf verzonden melden) telt hetzelfde pakket wel.
        self._order(
            status="ready_shipping",
            pickup_date=None,
            delivery_date=self.yesterday,
            shipping_method="pakket",
        )
        assert count_for_tenant(self.tenant) == 1

    def test_split_parent_telt_niet(self) -> None:
        self._order(is_split_parent=True)
        assert count_for_tenant(self.tenant) == 0

    def test_cancelled_does_not_count(self) -> None:
        self._order(status="cancelled")
        assert count_for_tenant(self.tenant) == 0

    def test_delivery_date_used_when_no_pickup_date(self) -> None:
        # effective_date = Coalesce(pickup_date, delivery_date): valt terug op delivery.
        self._order(pickup_date=None, delivery_date=self.yesterday)
        assert count_for_tenant(self.tenant) == 1

    def test_other_tenant_not_visible(self) -> None:
        self._order(tenant=self.other_tenant, customer=self.other_customer)
        assert count_for_tenant(self.tenant) == 0
        assert count_for_tenant(self.other_tenant) == 1

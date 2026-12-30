"""Gedeelde opzet van de websitesleuteltests (boekingsdag.dichtzetten)."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.core.cache import cache
from django.utils import timezone

from api.models import AgentScope
from api.services.agent_token import geef_uit
from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase
from customers.models import Customer
from orders.models import Order, OrderLine
from products.models import Product

BASIS = "/api/v1/agent/boekingsdagen/"
SCOPE = AgentScope.BOEKINGSDAG_DICHT.value


def _zondag(weken: int) -> date:
    vandaag = timezone.localdate()
    return vandaag + timedelta(days=(6 - vandaag.weekday()) % 7 + 7 * weken)


class _Basis(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        nakijken = patch("api.services.agent_boekingsdag.NAKIJKEN_SECONDEN", 0)
        nakijken.start()
        self.addCleanup(nakijken.stop)
        cache.clear()
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_OWNER, is_active=True
        )
        Tenant.objects.filter(pk=self.tenant.pk).update(agent_api_actief=True)
        self.tenant.refresh_from_db()
        self.workshop = Product.objects.create(
            tenant=self.tenant,
            name="Privéworkshop",
            is_active=True,
            is_boeking=True,
            daily_capacity=1,
            available_days=[7],
            vat_category=self.vat_laag,
        )
        self.uitgegeven = geef_uit(
            tenant=self.tenant,
            door=self.user,
            label="Website Korenschoof",
            scopes=[SCOPE],
            dagen=90,
            boekingsproduct_id=self.workshop.pk,
        )
        self.token = self.uitgegeven.token

    def boek_webshop(
        self, dag: date, status: str = "processing", product: Product | None = None
    ) -> None:
        klant = Customer.objects.create(
            tenant=product.tenant if product else self.tenant,
            name=f"Klant {dag} {status}",
            email=f"k{dag}{status}@example.com",
        )
        order = Order.objects.create(
            tenant=klant.tenant,
            customer=klant,
            pickup_date=dag,
            status=status,
            order_date=timezone.now(),
            total=Decimal("95.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=product or self.workshop,
            quantity=1,
            unit_price=Decimal("95.00"),
            total_price=Decimal("95.00"),
            total_tax=Decimal("7.84"),
            tax_rate=Decimal("0.0900"),
        )

"""De rem op nieuwe boekregels voor een SnelStart-bakkerij tijdens de certificering."""

from __future__ import annotations

from datetime import date

from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig
from orders.services.boekketen_rem import (
    factuur_betalen_aan,
    factuurroute_aan,
    nieuwe_boekregels_aan,
)


class BoekketenRemTests(MadeFlowTestCase):
    def test_snelstart_staat_stil_tot_en_met_21_december(self) -> None:
        AccountingConfig.objects.create(tenant=self.tenant, provider="snelstart")

        self.assertFalse(nieuwe_boekregels_aan(self.tenant, vandaag=date(2026, 12, 21)))
        self.assertTrue(nieuwe_boekregels_aan(self.tenant, vandaag=date(2026, 12, 22)))

    def test_andere_pakketten_en_geen_koppeling_gewoon_aan(self) -> None:
        self.assertTrue(nieuwe_boekregels_aan(self.tenant, vandaag=date(2026, 12, 4)))
        AccountingConfig.objects.create(tenant=self.tenant, provider="exact")
        self.assertTrue(nieuwe_boekregels_aan(self.tenant, vandaag=date(2026, 12, 4)))

    def test_kopiebon_en_factuur_betalen_zijn_losse_schakelaars(self) -> None:
        self.tenant.factuurroute_aan = True
        self.tenant.save(update_fields=["factuurroute_aan"])

        self.assertTrue(factuurroute_aan(self.tenant))
        self.assertFalse(factuur_betalen_aan(self.tenant))
        self.tenant.factuur_betalen_aan = True
        self.assertTrue(factuur_betalen_aan(self.tenant))

    def test_een_teruggave_bij_snelstart_maakt_tijdens_de_meting_geen_regel(self) -> None:
        from decimal import Decimal

        from django.test import override_settings
        from django.utils import timezone

        from orders.models import DailyRevenue, Order
        from orders.services.contant_teruggave import boek_contante_teruggave
        from payments.models import Payment

        AccountingConfig.objects.create(tenant=self.tenant, provider="snelstart")
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("2"),
        )
        Payment.objects.create(order=order, method="ideal", amount=Decimal("2"), status="paid")

        with override_settings(SNELSTART_BEVROREN_TOT=date(2999, 1, 1)):
            self.assertIsNone(boek_contante_teruggave(order))
        self.assertFalse(DailyRevenue.objects.exists())

"""Tests: de uitweg om rijen van de boekingenlijst te verwijderen, en wie hem gebruikt."""

from __future__ import annotations

from decimal import Decimal
from unittest import skipUnless

from django.db import transaction
from django.db.utils import DatabaseError

from core.test_base import TwoTenantTestCase, vereist_app
from orders.models import AccountingDelivery, AccountingEntry, DailyRevenue, Order
from orders.services.accounting_entry_purge import purge_accounting_list
from orders.tests_models_accounting_entry import DAG, POSTGRES, _delivery, _entry, _raw


class PurgeTests(TwoTenantTestCase):
    def test_opruimen_raakt_alleen_de_gevraagde_bakkerij_en_bronnen(self) -> None:
        keep = _entry(self.tenant, source=1)
        _delivery(_entry(self.tenant, source=2))
        other = _entry(self.other_tenant, source=2)
        self.assertEqual(purge_accounting_list(self.tenant, [2]), 1)
        self.assertEqual(set(AccountingEntry.objects.all()), {keep, other})
        self.assertEqual(AccountingDelivery.objects.count(), 0)
        self.assertEqual(purge_accounting_list(self.tenant, [99]), 0)

    @skipUnless(POSTGRES, "de weigering van DELETE zit in de Postgres-trigger")
    def test_na_opruimen_is_de_uitweg_weer_dicht(self) -> None:
        keep = _entry(self.tenant, source=1)
        _entry(self.tenant, source=2)
        with transaction.atomic():
            purge_accounting_list(self.tenant, [2])
            with self.assertRaises(DatabaseError):
                _raw("DELETE FROM orders_accountingentry WHERE id = %s", keep.pk)

    @vereist_app("platform_admin")
    def test_bakkerij_verwijderen_lukt_met_regels_en_pogingen(self) -> None:
        from platform_admin.tenant_service import delete_tenant

        entry = _entry(self.other_tenant)
        _delivery(entry, "failed", started=_delivery(entry))
        mine = _entry(self.tenant)
        delete_tenant(self.other_tenant)
        self.assertEqual(list(AccountingEntry.objects.all()), [mine])
        self.assertFalse(AccountingDelivery.objects.exists())

    @vereist_app("platform_admin")
    def test_demo_reset_neemt_de_regels_van_de_demo_dagomzet_mee(self) -> None:
        from platform_admin.demo_seed import remove_demo_data

        row = DailyRevenue.objects.create(tenant=self.tenant, date=DAG)
        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_number="DEMO-1",
            status="completed",
            order_date="2026-03-15T00:00:00Z",
            total=Decimal("5.00"),
            payment_method="mollie",
            daily_revenue=row,
        )
        _delivery(_entry(self.tenant, source=row.pk))
        keep = _entry(self.tenant, source=row.pk + 1000)
        remove_demo_data(self.tenant)
        self.assertEqual(list(AccountingEntry.objects.all()), [keep])

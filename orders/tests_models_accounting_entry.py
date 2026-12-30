"""Tests: de boekingenlijst kan alleen groeien, per bakkerij, op model en in de database."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest import skipUnless

from django.conf import settings
from django.db import IntegrityError, connection, transaction
from django.db.utils import DatabaseError

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import AccountingConfig, AccountingDelivery, AccountingEntry
from orders.models.accounting_entry import ALLOW_DELETE_SETTING, AccountingListImmutable

DAG = date(2026, 3, 15)
POSTGRES = connection.vendor == "postgresql"


def _entry(tenant: Any, source: int = 1, sequence: int = 1) -> AccountingEntry:
    return AccountingEntry.objects.create(
        tenant=tenant,
        kind=AccountingEntry.KIND_DAILY_REVENUE,
        source=source,
        sequence=sequence,
        field_version=1,
        revenue_date=DAG,
        booking_date=DAG,
        content={"lines": [], "payments": []},
        total_incl_vat=Decimal("5.00"),
        fingerprint="a" * 64,
    )


def _delivery(entry: AccountingEntry, state: str = "started", **extra: Any) -> AccountingDelivery:
    return AccountingDelivery.objects.create(
        tenant=entry.tenant, entry=entry, provider="exact", state=state, origin="night_run", **extra
    )


def _raw(sql: str, pk: int) -> None:
    with transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(sql, [pk])


class AppendOnlyTests(MadeFlowTestCase):
    def test_aanmaken_lukt_met_afloop_die_naar_gestart_verwijst(self) -> None:
        entry = _entry(self.tenant)
        started = _delivery(entry, administration="123", journal="91")
        outcome = _delivery(entry, "arrived", started=started, reference="26910001")
        self.assertEqual(list(entry.deliveries.all()), [started, outcome])
        self.assertEqual(list(started.outcomes.all()), [outcome])

    def test_model_weigert_wijzigen_en_verwijderen(self) -> None:
        entry = _entry(self.tenant)
        delivery = _delivery(entry)
        for row in (entry, delivery):
            manager = type(row).objects
            with self.assertRaises(AccountingListImmutable):
                row.save()
            with self.assertRaises(AccountingListImmutable):
                row.delete()
            with self.assertRaises(AccountingListImmutable):
                manager.filter(pk=row.pk).update(created_at=row.created_at)
            with self.assertRaises(AccountingListImmutable):
                manager.filter(pk=row.pk).delete()
            self.assertTrue(manager.filter(pk=row.pk).exists())

    def test_database_weigert_een_rauwe_update(self) -> None:
        entry = _entry(self.tenant)
        delivery = _delivery(entry)
        with self.assertRaises(DatabaseError):
            _raw("UPDATE orders_accountingentry SET withdrawn = TRUE WHERE id = %s", entry.pk)
        with self.assertRaises(DatabaseError):
            _raw(
                "UPDATE orders_accountingdelivery SET state = 'arrived' WHERE id = %s", delivery.pk
            )

    @skipUnless(POSTGRES, "de weigering van DELETE zit in de Postgres-trigger")
    def test_database_weigert_een_rauwe_delete(self) -> None:
        entry = _entry(self.tenant)
        delivery = _delivery(entry)
        with self.assertRaises(DatabaseError):
            _raw("DELETE FROM orders_accountingdelivery WHERE id = %s", delivery.pk)
        with self.assertRaises(DatabaseError):
            _raw("DELETE FROM orders_accountingentry WHERE id = %s", entry.pk)

    def test_zelfde_bron_en_volgnummer_wordt_geweigerd(self) -> None:
        _entry(self.tenant, source=7, sequence=1)
        _entry(self.tenant, source=7, sequence=2)
        with self.assertRaises(IntegrityError), transaction.atomic():
            _entry(self.tenant, source=7, sequence=2)

    def test_instelling_kent_ingangsdatum_en_stempel_en_zijn_leeg(self) -> None:
        config = AccountingConfig.objects.create(tenant=self.tenant, provider="moneybird")
        self.assertIsNone(config.list_from)
        self.assertIsNone(config.list_chain_ran_at)

    def test_de_uitweg_staat_alleen_in_de_opruimservice(self) -> None:
        """De sessie-instelling mag nergens anders gezet worden dan in de ene service."""
        toegestaan = {
            "orders/models/accounting_entry.py",
            "orders/services/accounting_entry_purge.py",
            "orders/tests_models_accounting_entry.py",
            "orders/migrations/0109_accounting_list.py",
        }
        gevonden = set()
        root = Path(settings.BASE_DIR)
        for path in root.rglob("*.py"):
            rel = path.relative_to(root).as_posix()
            if rel.startswith((".venv/", "venv/", "node_modules/")):
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            if "ALLOW_DELETE_SETTING" in text or ALLOW_DELETE_SETTING in text:
                gevonden.add(rel)
        self.assertEqual(gevonden - toegestaan, set())


class TenantIsolationTests(TwoTenantTestCase):
    def test_andere_bakkerij_leest_de_rij_niet(self) -> None:
        mine = _entry(self.tenant)
        _delivery(_entry(self.other_tenant))
        self.assertEqual(list(AccountingEntry.objects.for_tenant(self.tenant)), [mine])
        self.assertEqual(AccountingDelivery.objects.for_tenant(self.tenant).count(), 0)

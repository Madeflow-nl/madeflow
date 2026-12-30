"""Tests: terugleesrijen kunnen alleen groeien; het tijdstempel is één rij per administratie."""

from __future__ import annotations

from typing import Any
from unittest import skipUnless

from django.db import IntegrityError, transaction
from django.db.utils import DatabaseError

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import AccountingReadback, AccountingReadCursor
from orders.models.accounting_entry import AccountingListImmutable
from orders.services.accounting_entry_purge import purge_accounting_list
from orders.tests_models_accounting_entry import POSTGRES, _entry, _raw


def _readback(entry: Any, status: str = "open", **extra: Any) -> AccountingReadback:
    values: dict[str, Any] = {
        "tenant": entry.tenant,
        "entry": entry,
        "provider": "exact",
        "administration": "123",
        "reference": "f1dcd71d-b61d-4b4d-a79d-2639dd5eec85",
        "status": status,
        "amounts": {"8000|4": "-60.50"},
        "vat": {"4": "-10.50"},
        "line_ids": ["9445b882-0f11-415a-a7bd-0fee864e0c4e"],
        "matches": True,
    }
    values.update(extra)
    return AccountingReadback.objects.create(**values)


class ReadbackAppendOnlyTests(MadeFlowTestCase):
    def test_model_weigert_wijzigen_en_verwijderen(self) -> None:
        row = _readback(_entry(self.tenant))
        row.status = AccountingReadback.STATUS_GONE
        with self.assertRaises(AccountingListImmutable):
            row.save()
        with self.assertRaises(AccountingListImmutable):
            row.delete()
        with self.assertRaises(AccountingListImmutable):
            AccountingReadback.objects.filter(pk=row.pk).update(matches=False)

    def test_database_weigert_wijzigen(self) -> None:
        row = _readback(_entry(self.tenant))
        with self.assertRaises(DatabaseError):
            _raw("UPDATE orders_accountingreadback SET matches = false WHERE id = %s", row.pk)

    @skipUnless(POSTGRES, "de weigering van DELETE zit in de Postgres-trigger")
    def test_database_weigert_verwijderen(self) -> None:
        row = _readback(_entry(self.tenant))
        with self.assertRaises(DatabaseError):
            _raw("DELETE FROM orders_accountingreadback WHERE id = %s", row.pk)


class ReadCursorTests(TwoTenantTestCase):
    def test_een_tijdstempel_per_bakkerij_pakket_en_administratie(self) -> None:
        cursor = AccountingReadCursor.objects.create(
            tenant=self.tenant, provider="exact", administration="123"
        )
        self.assertEqual((cursor.lines_since, cursor.deleted_since), (1, 1))
        AccountingReadCursor.objects.create(
            tenant=self.other_tenant, provider="exact", administration="123"
        )
        AccountingReadCursor.objects.create(
            tenant=self.tenant, provider="exact", administration="9"
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            AccountingReadCursor.objects.create(
                tenant=self.tenant, provider="exact", administration="123"
            )
        self.assertEqual(AccountingReadCursor.objects.for_tenant(self.tenant).count(), 2)


class ReadbackPurgeTests(TwoTenantTestCase):
    def test_opruimen_neemt_de_terugleesrijen_van_die_bronnen_mee(self) -> None:
        keep = _readback(_entry(self.tenant, source=1))
        _readback(_entry(self.tenant, source=2))
        other = _readback(_entry(self.other_tenant, source=2))
        self.assertEqual(purge_accounting_list(self.tenant, [2]), 1)
        self.assertEqual(set(AccountingReadback.objects.all()), {keep, other})

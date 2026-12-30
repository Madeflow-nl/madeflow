"""Tests: record_entry en withdraw_entry leggen vast op vingerafdruk, en nooit iets anders."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import AccountingConfig, AccountingDelivery, AccountingEntry, DailyRevenue
from orders.services import accounting_entries as entries
from orders.services.accounting_entries import record_entry, withdraw_entry

DAG = date(2026, 3, 15)
LINES = [
    {"ledger_category": "8001", "rate": "0.0900", "base": "100.00", "amount": "9.00"},
    {"ledger_category": "8002", "rate": "0.2100", "base": "10.00", "amount": "2.10"},
]
PAYMENTS = [{"method": "mollie", "amount": "100.00"}, {"method": "contant", "amount": "21.10"}]


def _config(tenant: Any, list_from: date | None = DAG) -> AccountingConfig:
    return AccountingConfig.objects.create(tenant=tenant, provider="moneybird", list_from=list_from)


def _row(tenant: Any, **extra: Any) -> DailyRevenue:
    fields: dict[str, Any] = {
        "tenant": tenant,
        "date": DAG,
        "total_incl_vat": Decimal("121.10"),
        "ledger_vat_breakdown": LINES,
        "payment_breakdown": PAYMENTS,
    }
    return DailyRevenue.objects.create(**(fields | extra))


def _made(result: entries.EntryResult) -> AccountingEntry:
    assert result.entry is not None
    return result.entry


def _attempt(entry: AccountingEntry) -> AccountingDelivery:
    return AccountingDelivery.objects.create(
        tenant=entry.tenant, entry=entry, provider="exact", state="started", origin="night_run"
    )


class RecordEntryTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        _config(self.tenant)

    def test_zelfde_inhoud_twee_keer_geeft_een_regel(self) -> None:
        row = _row(self.tenant)
        first = record_entry(row)
        self.assertEqual((first.outcome, record_entry(row).outcome), ("created", "unchanged"))
        entry = AccountingEntry.objects.get()
        self.assertEqual((entry.source, entry.sequence, entry.kind), (row.pk, 1, "daily_revenue"))
        self.assertEqual((entry.revenue_date, entry.booking_date), (DAG, DAG))
        self.assertEqual(entry.total_incl_vat, Decimal("121.10"))
        self.assertEqual(entry.content["lines"][0]["incl"], "109.00")
        self.assertEqual(entry.content["payments"][0], {"group": "contant", "amount": "21.10"})

    def test_namen_aantal_en_status_veranderen_de_vingerafdruk_niet(self) -> None:
        row = _row(self.tenant)
        record_entry(row)
        row.order_count = 12
        row.accounting_sync_status = "failed"
        row.category_breakdown = [{"ledger_category": "8001", "category_name": "Andere naam"}]
        row.save()
        self.assertEqual(record_entry(row).outcome, "unchanged")

    def test_andere_volgorde_en_schrijfwijze_is_dezelfde_vingerafdruk(self) -> None:
        row = _row(self.tenant)
        record_entry(row)
        row.ledger_vat_breakdown = [LINES[1], LINES[0] | {"rate": "0.09", "base": "100"}]
        row.payment_breakdown = PAYMENTS[::-1]
        row.save()
        self.assertEqual(record_entry(row).outcome, "unchanged")

    def test_inhoud_a_b_a_geeft_drie_volgnummers(self) -> None:
        row = _row(self.tenant)
        outcomes = [record_entry(row).outcome]
        for total in ("130.00", "121.10"):
            row.total_incl_vat = Decimal(total)
            row.save()
            outcomes.append(record_entry(row).outcome)
        self.assertEqual(outcomes, ["created", "replaced", "replaced"])
        self.assertEqual(
            list(AccountingEntry.objects.values_list("sequence", flat=True)), [1, 2, 3]
        )

    def test_boekdatum_bepaalt_of_er_een_regel_komt(self) -> None:
        early = _row(self.tenant, date=date(2026, 3, 14))
        self.assertEqual(record_entry(early).outcome, "out_of_scope")
        correction = _row(self.tenant, date=date(2026, 3, 1), is_correction=True, booking_date=DAG)
        result = record_entry(correction)
        self.assertEqual((result.outcome, _made(result).kind), ("created", "correction"))
        self.assertEqual(_made(result).revenue_date, date(2026, 3, 1))
        self.assertEqual(AccountingEntry.objects.count(), 1)

    def test_zonder_ingangsdatum_of_instelling_komt_er_geen_regel(self) -> None:
        row = _row(self.tenant)
        AccountingConfig.objects.filter(tenant=self.tenant).update(list_from=None)
        self.assertEqual(record_entry(row).outcome, "out_of_scope")
        AccountingConfig.objects.filter(tenant=self.tenant).delete()
        self.assertEqual(record_entry(row).outcome, "out_of_scope")
        self.assertFalse(AccountingEntry.objects.exists())

    def test_rij_met_alleen_nullen_krijgt_een_regel_met_nullen(self) -> None:
        row = _row(
            self.tenant,
            total_incl_vat=Decimal("0.00"),
            ledger_vat_breakdown=[],
            payment_breakdown=[],
        )
        result = record_entry(row)
        self.assertEqual(result.outcome, "created")
        self.assertEqual(_made(result).content, {"lines": [], "payments": []})

    def test_lege_of_onleesbare_verdeling_is_een_fout(self) -> None:
        cases: tuple[dict[str, Any], ...] = (
            {"ledger_vat_breakdown": []},
            {"payment_breakdown": []},
            {"ledger_vat_breakdown": [{"ledger_category": "8001", "rate": "0.09"}]},
            {"payment_breakdown": [{"method": "mollie", "amount": "veel"}]},
        )
        for extra in cases:
            result = record_entry(_row(self.tenant, location=None, is_correction=True, **extra))
            self.assertEqual(result.outcome, "error", extra)
            self.assertTrue(result.reason)
        self.assertFalse(AccountingEntry.objects.exists())

    def test_betaalwijze_buiten_de_boekgroepen_is_een_fout(self) -> None:
        row = _row(self.tenant, payment_breakdown=[{"method": "tegoedbon", "amount": "121.10"}])
        result = record_entry(row)
        self.assertEqual(result.outcome, "error")
        self.assertIn("tegoedbon", result.reason)
        self.assertFalse(AccountingEntry.objects.exists())

    def test_afrekenen_bij_afhalen_wordt_vastgelegd_als_online(self) -> None:
        row = _row(
            self.tenant,
            payment_breakdown=[
                {"method": "cod", "amount": "21.10"},
                {"method": "mollie", "amount": "100.00"},
            ],
        )
        entry = record_entry(row).entry
        assert entry is not None  # noqa: S101
        self.assertEqual(entry.content["payments"], [{"group": "mollie", "amount": "121.10"}])

    def test_bron_met_verzendpoging_ligt_vast(self) -> None:
        row = _row(self.tenant)
        locked = record_entry(row).entry
        assert locked is not None
        _attempt(locked)
        self.assertEqual(record_entry(row).outcome, "unchanged")
        row.total_incl_vat = Decimal("130.00")
        row.save()
        result = record_entry(row)
        self.assertEqual((result.outcome, result.entry), ("changed_while_locked", locked))
        self.assertEqual(AccountingEntry.objects.count(), 1)

    def test_bron_houdt_de_veldenversie_van_zijn_eerste_regel(self) -> None:
        row = _row(self.tenant)
        record_entry(row)
        row.total_incl_vat = Decimal("130.00")
        row.save()
        with (
            patch.object(entries, "FIELD_VERSION", 2),
            patch.dict(entries._CONTENT, {2: entries._content_v1}),
        ):
            self.assertEqual(_made(record_entry(row)).field_version, 1)
            self.assertEqual(
                _made(record_entry(_row(self.tenant, is_correction=True))).field_version, 2
            )

    def test_gelijktijdige_aanroep_geeft_een_regel_en_geen_fout(self) -> None:
        """De andere aanroep schreef al; onze lezing was oud. De unieke sleutel houdt ons tegen."""
        row = _row(self.tenant)
        record_entry(row)
        stale = AccountingEntry.objects.none()
        with patch.object(
            entries, "_entries", side_effect=[stale, stale, entries._entries(1, row.pk)]
        ):
            result = record_entry(row)
        self.assertEqual(result.outcome, "unchanged")
        self.assertEqual(AccountingEntry.objects.count(), 1)

    def test_verdwenen_rij_geeft_missing(self) -> None:
        row = _row(self.tenant)
        DailyRevenue.objects.filter(pk=row.pk).delete()
        self.assertEqual(record_entry(row).outcome, "missing")


class WithdrawEntryTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        _config(self.tenant)
        self.row = _row(self.tenant)
        self.entry = _made(record_entry(self.row))
        self.source = self.row.pk

    def test_bestaande_rij_wordt_niet_ingetrokken(self) -> None:
        self.assertEqual(withdraw_entry(self.tenant, self.source).outcome, "error")
        self.assertEqual(AccountingEntry.objects.count(), 1)

    def test_verdwenen_bron_zonder_poging_krijgt_een_intrekregel(self) -> None:
        DailyRevenue.objects.filter(pk=self.source).delete()
        result = withdraw_entry(self.tenant, self.source)
        entry = result.entry
        assert entry is not None
        self.assertEqual((result.outcome, entry.sequence, entry.withdrawn), ("withdrawn", 2, True))
        self.assertEqual((entry.total_incl_vat, entry.revenue_date), (Decimal("0.00"), DAG))
        self.assertEqual(entry.content, {"lines": [], "payments": []})
        self.assertEqual(withdraw_entry(self.tenant, self.source).outcome, "unchanged")
        self.assertEqual(AccountingEntry.objects.count(), 2)

    def test_verdwenen_bron_met_poging_is_een_fout_zonder_regel(self) -> None:
        _attempt(self.entry)
        DailyRevenue.objects.filter(pk=self.source).delete()
        result = withdraw_entry(self.tenant, self.source)
        self.assertEqual((result.outcome, result.entry), ("gone_while_locked", self.entry))
        self.assertEqual(AccountingEntry.objects.count(), 1)

    def test_gelijktijdig_intrekken_geeft_een_intrekregel_en_geen_fout(self) -> None:
        DailyRevenue.objects.filter(pk=self.source).delete()
        withdraw_entry(self.tenant, self.source)
        stale = AccountingEntry.objects.filter(pk=self.entry.pk)
        fresh = entries._entries(self.tenant.pk, self.source)
        with patch.object(entries, "_entries", side_effect=[stale, fresh]):
            self.assertEqual(withdraw_entry(self.tenant, self.source).outcome, "unchanged")
        self.assertEqual(AccountingEntry.objects.count(), 2)

    def test_onbekende_bron_doet_niets(self) -> None:
        self.assertEqual(withdraw_entry(self.tenant, 999_999).outcome, "missing")


class EntryTenantTests(TwoTenantTestCase):
    def test_regel_van_een_andere_bakkerij_wordt_nooit_geraakt(self) -> None:
        _config(self.tenant)
        _config(self.other_tenant)
        row = _row(self.tenant)
        other = AccountingEntry.objects.create(
            tenant=self.other_tenant,
            kind="daily_revenue",
            source=row.pk,
            sequence=1,
            field_version=1,
            revenue_date=DAG,
            booking_date=DAG,
            content={"lines": [], "payments": []},
            fingerprint="b" * 64,
        )
        _attempt(other)
        result = record_entry(row)
        self.assertEqual((result.outcome, _made(result).sequence), ("created", 1))
        self.assertEqual(withdraw_entry(self.other_tenant, row.pk + 1).outcome, "missing")
        DailyRevenue.objects.filter(pk=row.pk).delete()
        self.assertEqual(withdraw_entry(self.tenant, row.pk).outcome, "withdrawn")
        self.assertEqual(AccountingEntry.objects.filter(tenant=self.other_tenant).get(), other)


class KastellingNaastDagomzetTests(MadeFlowTestCase):
    """PLAN_KASLADES 6a: een kastelling met hetzelfde bronnummer raakt de dagomzet nooit."""

    def setUp(self) -> None:
        super().setUp()
        _config(self.tenant)

    def test_zelfde_bron_eigen_reeks_en_dagomzet_ongemoeid(self) -> None:
        from orders.services.accounting_delivery_state import waiting_entries

        row = _row(self.tenant)
        dagomzet = _made(record_entry(row))
        telling = AccountingEntry.objects.create(
            tenant=self.tenant,
            kind=AccountingEntry.KIND_CASH_COUNT,
            source=row.pk,
            sequence=1,
            field_version=1,
            revenue_date=DAG,
            booking_date=DAG,
            content={"afdracht": "50.00"},
            fingerprint="t",
        )
        _attempt(telling)
        self.assertEqual(entries._entries(self.tenant.pk, row.pk).get(), dagomzet)
        self.assertEqual(record_entry(row).outcome, "unchanged")
        self.assertEqual(waiting_entries(self.tenant)[row.pk][0], dagomzet)
        self.assertEqual(list(AccountingEntry.objects.kastellingen()), [telling])
        self.assertEqual(
            list(AccountingDelivery.objects.kastellingen().values_list("entry", flat=True)),
            [telling.pk],
        )

"""Tests: teruglezen uit Exact (ADR-0021, aanvulling 26 november 2026).

De echte stekker boekt via de verzenddeur in een nagespeeld kasboek; daarna leest
``exact_readback`` terug via de sync-endpoints. Een kasboekregel met een inclusief-code komt terug
als bedrag exclusief met de btw van Exact ernaast (proef 7 dec 2026, PLAN_EXACT_KASBOEK).
"""

from __future__ import annotations

import re
from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.utils import timezone

from core.exceptions import AccountingSyncError
from core.test_base import TwoTenantTestCase
from orders.management.commands.generate_daily_revenue import Command
from orders.models import AccountingDelivery, AccountingReadback, AccountingReadCursor
from orders.services.accounting_delivery_state import (
    arrived_delivery,
    booking_snapshot,
    sent_booking,
)
from orders.services.accounting_list_report import build_report
from orders.services.accounting_readback_notice import readback_state
from orders.services.providers import exact_readback
from orders.tests_exact_fixtures import DIVISION, FakeResponse, rows_as_results
from orders.tests_services_exact_list_storing import DAG, FakeExact, StoringBase

_MAINTENANCE = "orders.services.providers.exact_client.in_maintenance_window"


def readback_lines(tenant: Any) -> list[str]:
    """Wat de bakker te horen krijgt, als korte regels (verdwenen, dan anders)."""
    state = readback_state(tenant)
    return [f"Dagomzet {r.entry.source} is verdwenen" for r in state.gone] + [
        f"Dagomzet {r.entry.source} (omzetdag {r.entry.revenue_date}) staat er anders in"
        for r in state.changed
    ]


class SyncExact(FakeExact):
    """Het nagespeelde dagboek, plus status, regel-id's, btw van Exact en de sync-endpoints."""

    def __init__(self) -> None:
        super().__init__()
        self.stamp = 1000
        self.changes: list[dict[str, Any]] = []
        self.deleted: list[dict[str, Any]] = []
        self.status: dict[str, int] = {}
        self.blind = False
        self.next_link = ""

    def touch(self, entry_id: str) -> None:
        self.stamp += 1
        self.changes.append({"Timestamp": str(self.stamp), "EntryID": entry_id})

    def _book(self, entry_id: str) -> dict[str, Any] | None:
        return next((b for b in self.books.values() if b["id"] == entry_id), None)

    def request(self, method: str, url: str, **kwargs: Any) -> FakeResponse:
        if method == "POST":
            response = super().request(method, url, **kwargs)
            self.touch(response.json()["d"]["EntryID"])
            return response
        since = re.search(r"Timestamp gt (\d+)", url)
        if since:
            return self._sync(url, int(since.group(1)))
        guid = re.search(r"guid'([0-9a-f-]+)'", url)
        if guid and "CashEntryLines" not in url:
            book = None if self.blind else self._book(guid.group(1))
            rows = [
                {
                    "EntryID": guid.group(1),
                    "JournalCode": "10",
                    "Status": self.status.get(guid.group(1), 20),
                }
            ]
            return rows_as_results(rows if book else [])
        if guid:
            book = self._book(guid.group(1))
            return rows_as_results(self._lines(book) if book else [])
        if self.blind:
            return rows_as_results([])
        return super().request(method, url, **kwargs)

    def _lines(self, book: dict[str, Any]) -> list[dict[str, Any]]:
        rows = []
        for i, line in enumerate(book["lines"]):
            # In het boek staat het bedrag inclusief; Exact geeft exclusief plus de btw terug.
            vat = round(line["AmountFC"] * 9 / 109, 2) if line["VATCode"] else None
            excl = round(line["AmountFC"] - vat, 2) if vat is not None else line["AmountFC"]
            rows.append(
                {
                    **line,
                    "EntryID": book["id"],
                    "ID": f"{book['id'][:-3]}{i:03d}",
                    "AmountFC": excl,
                    "AmountVATFC": vat,
                }
            )
        return rows

    def _sync(self, url: str, since: int) -> FakeResponse:
        self.calls.append("sync")
        rows = self.deleted if "Deleted" in url else self.changes
        return rows_as_results([r for r in rows if int(r["Timestamp"]) > since], self.next_link)


class ReadbackBase(StoringBase):
    exact: SyncExact

    def setUp(self) -> None:
        super().setUp()
        self.exact = SyncExact()
        patcher = patch(
            "orders.services.providers.exact_client.requests.request",
            side_effect=self.exact.request,
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self._deliver()
        self.entry_id = next(iter(self.exact.books.values()))["id"]

    def _run(self) -> exact_readback.ReadbackResult:
        return exact_readback.read_back(self.config)

    def _last(self) -> AccountingReadback:
        row: AccountingReadback | None = (
            AccountingReadback.objects.filter(tenant=self.tenant).order_by("pk").last()
        )
        assert row is not None  # noqa: S101
        return row

    def _cursor(self) -> AccountingReadCursor:
        return AccountingReadCursor.objects.get(tenant=self.tenant, administration=DIVISION)


class ReadbackTests(ReadbackBase):
    def test_aangekomen_boeking_wordt_teruggelezen_met_de_btw_van_exact(self) -> None:
        result = self._run()
        self.assertEqual((result.read, result.stored, result.not_read), (1, 1, ""))
        row = self._last()
        self.assertEqual(row.status, AccountingReadback.STATUS_OPEN)
        self.assertTrue(row.matches)
        # Kasboekregel: omzet de kas in, dus de btw van Exact positief (proef 7 dec 2026: 66,06).
        self.assertEqual(row.vat, {"3": "9.00"})
        self.assertEqual(row.reference, self.entry_id)
        self.assertEqual(self._cursor().lines_since, self.exact.stamp)

    def test_tweede_run_zonder_wijziging_leest_en_bewaart_niets(self) -> None:
        self._run()
        result = self._run()
        self.assertEqual((result.read, result.stored), (0, 0))
        self.assertEqual(AccountingReadback.objects.filter(tenant=self.tenant).count(), 1)

    def test_andere_bedragen_in_exact_geven_een_afwijking(self) -> None:
        self._run()
        book = self.exact._book(self.entry_id)
        assert book is not None  # noqa: S101
        book["lines"][0]["AmountFC"] += 1.0
        self.exact.touch(self.entry_id)
        self.assertEqual(self._run().stored, 1)
        self.assertFalse(self._last().matches)

    def test_verwerkt_in_exact_wordt_een_nieuwe_rij(self) -> None:
        self._run()
        self.exact.status[self.entry_id] = 50
        self.exact.touch(self.entry_id)
        self._run()
        self.assertEqual(self._last().status, AccountingReadback.STATUS_PROCESSED)
        self.assertTrue(self._last().matches)

    def test_verwijderde_boeking_is_verdwenen_als_lezen_aantoonbaar_werkt(self) -> None:
        self._run()
        line_id = self._last().line_ids[0]
        self.exact.books.clear()
        self.exact.stamp += 1
        self.exact.deleted.append(
            {"Timestamp": str(self.exact.stamp), "EntityKey": line_id, "EntityType": 1}
        )
        self._run()
        self.assertEqual(self._last().status, AccountingReadback.STATUS_GONE)
        self.assertFalse(self._last().matches)
        self.assertEqual(self._run().read, 0)

    def test_lege_lijst_zonder_leesrecht_is_niet_verdwenen(self) -> None:
        self._run()
        line_id = self._last().line_ids[0]
        self.exact.blind = True
        self.exact.deleted.append({"Timestamp": "99999", "EntityKey": line_id, "EntityType": 1})
        before = self._cursor().deleted_since
        result = self._run()
        self.assertIn("rechten", result.not_read)
        self.assertEqual(self._last().status, AccountingReadback.STATUS_OPEN)
        self.assertEqual(self._cursor().deleted_since, before)

    def test_onderhoudsvenster_meldt_niet_teruggelezen_en_laat_het_tijdstempel_staan(self) -> None:
        with patch(_MAINTENANCE, return_value=True):
            result = self._run()
        self.assertIn("onderhoud", result.not_read)
        self.assertFalse(result.complete)
        self.assertEqual(self._cursor().lines_since, 1)
        self.assertFalse(AccountingReadback.objects.filter(tenant=self.tenant).exists())

    def test_plafond_op_paginas_gaat_de_volgende_nacht_verder(self) -> None:
        self.exact.next_link = f"https://start.exactonline.nl/api/v1/{DIVISION}/sync/volgende"
        with patch.object(exact_readback, "MAX_PAGES", 1):
            result = self._run()
        self.assertFalse(result.complete)
        self.assertIn("volgende nacht", result.not_read)
        self.assertEqual(self._cursor().lines_since, self.exact.stamp)

    def test_vervolglink_naar_andere_administratie_wordt_geweigerd(self) -> None:
        self.exact.next_link = "https://start.exactonline.nl/api/v1/999/sync/volgende"
        result = self._run()
        self.assertIn("andere administratie", result.not_read)
        self.assertEqual(self._cursor().lines_since, 1)


class ReadbackTenantTests(TwoTenantTestCase):
    def test_aankomst_van_een_andere_bakkerij_telt_niet_mee(self) -> None:
        from orders.tests_models_accounting_entry import _entry

        entry = _entry(self.other_tenant)
        AccountingDelivery.objects.create(
            tenant=self.other_tenant,
            entry=entry,
            provider="exact",
            administration=DIVISION,
            state="arrived",
            origin="night_run",
            reference="33333333-aaaa-4bbb-8ccc-000000000001",
        )
        config = type("Config", (), {"tenant": self.tenant})()
        self.assertEqual(exact_readback._arrived(config, DIVISION), {})


class ReadbackReportTests(ReadbackBase):
    def _report(self) -> list[str]:
        report = build_report(self.tenant, None, DAG + timedelta(days=1))
        assert report is not None  # noqa: S101
        return [line for line in report.lines if "anders in" in line or "verdwenen" in line]

    def test_gelijk_teruggelezen_geeft_geen_regel(self) -> None:
        self._run()
        self.assertEqual(readback_lines(self.tenant), [])

    def test_afwijking_en_verdwenen_staan_in_de_melding_tot_het_weer_klopt(self) -> None:
        self._run()
        book = self.exact._book(self.entry_id)
        assert book is not None  # noqa: S101
        book["lines"][0]["AmountFC"] += 1.0
        self.exact.touch(self.entry_id)
        self._run()
        self.assertEqual(len(readback_lines(self.tenant)), 1)
        self.assertIn(
            f"Dagomzet {self.row.pk} (omzetdag {DAG}) staat er anders in",
            readback_lines(self.tenant)[0],
        )
        # De administratie is van de klant: niet in de nachtmail aan MadeFlow-beheer.
        self.assertEqual(self._report(), [])
        book["lines"][0]["AmountFC"] -= 1.0
        self.exact.touch(self.entry_id)
        self._run()
        self.assertEqual(readback_lines(self.tenant), [])

    def test_verdwenen_in_de_melding(self) -> None:
        self._run()
        line_id = self._last().line_ids[0]
        self.exact.books.clear()
        self.exact.deleted.append({"Timestamp": "99999", "EntityKey": line_id, "EntityType": 1})
        self._run()
        self.assertIn("is verdwenen", readback_lines(self.tenant)[0])

    def _command(self) -> Command:
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        command = Command()
        command.read_back_notes = {}
        command.started_at = timezone.now()
        return command

    def test_nachtketen_slaat_een_uitgezette_koppeling_over(self) -> None:
        command = Command()
        command.read_back_notes = {}
        command._read_back(self.tenant)
        self.assertFalse(AccountingReadback.objects.filter(tenant=self.tenant).exists())

    def test_nachtketen_meldt_niet_teruggelezen_met_reden(self) -> None:
        command = self._command()
        command.read_back_notes = {}
        with patch(_MAINTENANCE, return_value=True):
            command._read_back(self.tenant)
        self.assertIn("onderhoud", " ".join(command.read_back_notes[self.tenant.pk]))

    def test_nachtketen_leest_terug_voor_exact(self) -> None:
        command = self._command()
        # De eindtoets heeft eigen tests (tests_services_exact_month_check).
        with patch(
            "orders.services.providers.exact_provider.ExactProvider.check_months",
            return_value=[],
        ):
            command._read_back(self.tenant)
        self.assertEqual(command.read_back_notes, {})
        self.assertTrue(AccountingReadback.objects.filter(tenant=self.tenant).exists())


class ReadbackLinesTenantTests(TwoTenantTestCase):
    def test_alleen_de_eigen_terugleesrijen(self) -> None:
        from orders.tests_models_accounting_entry import _entry
        from orders.tests_models_accounting_readback import _readback

        entry = _entry(self.other_tenant)
        AccountingDelivery.objects.create(
            tenant=self.other_tenant,
            entry=entry,
            provider="exact",
            administration=DIVISION,
            state="arrived",
            origin="night_run",
            reference="r",
        )
        _readback(entry, status="gone", matches=False)
        self.assertEqual(readback_lines(self.tenant), [])
        self.assertEqual(len(readback_lines(self.other_tenant)), 1)


class ReadbackKoudeBlikTests(ReadbackBase):
    """Bevindingen 2, 3 en 4 van de koude blik van 26 november 2026."""

    def _change_revenue_account(self) -> None:
        from copy import deepcopy

        from orders.services.providers import exact_setup

        creds = deepcopy(self.config.credentials)
        setup = creds[exact_setup.SETUP_KEY]
        setup["vat"]["0.0900"]["revenue_account"] = "99999999-9999-4999-8999-999999999999"
        self.config.credentials = creds
        self.config.save(update_fields=["credentials"])

    def test_inrichting_na_het_boeken_wijzigen_geeft_geen_afwijking(self) -> None:
        self._change_revenue_account()
        self.exact.status[self.entry_id] = 50
        self._run()
        self.assertTrue(self._last().matches)
        self.assertEqual(readback_lines(self.tenant), [])

    def _rebook_under_new_id(self) -> str:
        book = self.exact._book(self.entry_id)
        assert book is not None  # noqa: S101
        book["id"] = "44444444-aaaa-4bbb-8ccc-000000000001"
        self.exact.touch(book["id"])
        return str(book["id"])

    def test_onder_ander_kenmerk_gevonden_wordt_daarna_gevolgd(self) -> None:
        self._run()
        new_id = self._rebook_under_new_id()
        self.exact.deleted.append(
            {"Timestamp": "99999", "EntityKey": self._last().line_ids[0], "EntityType": 1}
        )
        self._run()
        self.assertEqual(self._last().reference, new_id)
        book = self.exact._book(new_id)
        assert book is not None  # noqa: S101
        book["lines"][0]["AmountFC"] += 1.0
        self.exact.touch(new_id)
        self.assertEqual(self._run().read, 1)
        self.assertFalse(self._last().matches)

    def test_verdwenen_daarna_opnieuw_aangekomen_wordt_weer_gelezen(self) -> None:
        self._run()
        old = AccountingReadback.objects.filter(tenant=self.tenant).get()
        AccountingReadback.objects.create(
            tenant=self.tenant,
            entry=old.entry,
            provider="exact",
            administration=DIVISION,
            reference=self.entry_id,
            status=AccountingReadback.STATUS_GONE,
            matches=False,
        )
        new_id = self._rebook_under_new_id()
        started = AccountingDelivery.objects.filter(entry=old.entry, state="started").first()
        AccountingDelivery.objects.create(
            tenant=self.tenant,
            entry=old.entry,
            provider="exact",
            administration=DIVISION,
            journal=started.journal if started else "",
            state="arrived",
            reference=new_id,
            started=started,
            origin="night_run",
        )
        self._run()
        self.assertEqual(self._last().reference, new_id)
        self.assertEqual(readback_lines(self.tenant), [])

    def test_kenmerk_dat_geen_exact_id_is_legt_het_teruglezen_niet_stil(self) -> None:
        from orders.tests_models_accounting_entry import _entry

        entry = _entry(self.tenant, source=999_999)
        AccountingDelivery.objects.create(
            tenant=self.tenant,
            entry=entry,
            provider="exact",
            administration=DIVISION,
            state="arrived",
            reference="26910001",
            origin="admin",
        )
        result = self._run()
        self.assertEqual(result.not_read, "")
        self.assertIn("999999: kenmerk 26910001 is geen Exact-id", result.skipped[0])
        self.assertEqual(self._cursor().lines_since, self.exact.stamp)
        self.assertEqual(self._last().reference, self.entry_id)


class ReadbackKenmerkConflictTests(ReadbackBase):
    """Koude blik 7 dec 2026 (laag 4): één dubbel kenmerk legt het teruglezen niet stil."""

    def test_dubbel_kenmerk_slaat_alleen_die_boeking_over(self) -> None:
        from orders.services.providers import exact_daily_revenue

        self._run()
        line_id = self._last().line_ids[0]
        self.exact.books.clear()
        self.exact.stamp += 1
        self.exact.deleted.append(
            {"Timestamp": str(self.exact.stamp), "EntityKey": line_id, "EntityType": 1}
        )
        conflict = exact_daily_revenue.MarkerConflict("kenmerk [MF 1] staat in 2 kasboekingen")
        with patch.object(exact_daily_revenue, "find_list_booking", side_effect=conflict):
            result = self._run()
        self.assertEqual(result.not_read, "")
        self.assertTrue(result.complete)
        self.assertIn("staat in 2 kasboekingen", result.skipped[0])
        self.assertNotEqual(self._last().status, AccountingReadback.STATUS_GONE)


class SnapshotHelperTests(ReadbackBase):
    """booking_snapshot, sent_booking en arrived_delivery (accounting_delivery_state)."""

    def test_snapshot_heen_en_terug(self) -> None:
        from orders.services.providers.contract import ListBooking

        booking = ListBooking(
            administration=DIVISION,
            journal="91",
            number=1,
            booking_date=DAG,
            amounts={"a|3": Decimal("-109.00"), "b|": Decimal("109")},
            payload={},
        )
        snap = booking_snapshot(booking)
        self.assertEqual(snap["amounts"], {"a|3": "-109.00", "b|": "109.00"})
        started = AccountingDelivery.objects.filter(tenant=self.tenant, state="started").first()
        assert started is not None  # noqa: S101
        self.assertIsNotNone(started.booking)

    def test_geldende_aankomst_met_zijn_snapshot(self) -> None:
        from orders.models import AccountingEntry

        entry = AccountingEntry.objects.filter(tenant=self.tenant).get()
        delivery = arrived_delivery(entry)
        assert delivery is not None  # noqa: S101
        sent = sent_booking(delivery)
        assert sent is not None  # noqa: S101
        self.assertEqual(sent[0], DAG)
        self.assertIn(Decimal("109.00"), sent[1].values())

    def test_verklaring_opnieuw_maakt_de_aankomst_ongeldig(self) -> None:
        from orders.models import AccountingEntry

        entry = AccountingEntry.objects.filter(tenant=self.tenant).get()
        AccountingDelivery.objects.create(
            tenant=self.tenant,
            entry=entry,
            provider="exact",
            state="failed",
            reason_code="declared",
            origin="admin",
        )
        entry = AccountingEntry.objects.get(pk=entry.pk)
        self.assertIsNone(arrived_delivery(entry))

    def test_zonder_snapshot_geen_verstuurde_boeking(self) -> None:
        from orders.tests_models_accounting_entry import _delivery, _entry

        self.assertIsNone(sent_booking(_delivery(_entry(self.tenant, source=5), "started")))


class VerklaarBase(ReadbackBase):
    """Hulp: een tweede boeking in Exact en een met de hand verklaarde poging."""

    def _new_book(self, entry_id: str) -> None:
        book = self.exact._book(self.entry_id)
        assert book is not None  # noqa: S101
        self.exact.books[(77_777_777, DAG.year)] = {
            "id": entry_id,
            "lines": [dict(line) for line in book["lines"]],
        }
        self.exact.touch(entry_id)

    def _declare(self, reference: str) -> AccountingDelivery:
        from orders.models import AccountingEntry

        entry = AccountingEntry.objects.filter(tenant=self.tenant).get()
        AccountingDelivery.objects.create(
            tenant=self.tenant,
            entry=entry,
            provider="exact",
            state="failed",
            reason_code="declared",
            origin="admin",
        )
        return AccountingDelivery.objects.create(
            tenant=self.tenant,
            entry=entry,
            provider="exact",
            administration=DIVISION,
            journal="91",
            state="arrived",
            reason_code="declared",
            reference=reference,
            origin="admin",
        )


class ReadbackRondeTweeTests(VerklaarBase):
    """Koude blik ronde 2 (26 november 2026): eigendom per poging, één boeking stopt niets."""

    def test_handboeking_na_verwijderen_is_niet_verdwenen(self) -> None:
        self._run()
        r2 = "55555555-aaaa-4bbb-8ccc-000000000002"
        self._new_book(r2)
        del self.exact.books[
            next(k for k, b in self.exact.books.items() if b["id"] == self.entry_id)
        ]
        self._declare(r2)
        self._run()
        self.assertEqual(self._last().reference, r2)
        self.assertEqual(self._last().status, AccountingReadback.STATUS_OPEN)
        self.assertEqual(readback_lines(self.tenant), [])

    def test_nieuwe_verklaring_naast_de_oude_boeking_wordt_gelezen(self) -> None:
        self._run()
        r2 = "55555555-aaaa-4bbb-8ccc-000000000003"
        self._new_book(r2)
        self._declare(r2)
        self.assertEqual(self._run().read, 1)
        self.assertEqual(self._last().reference, r2)

    def test_kenmerk_in_hoofdletters_wordt_bij_een_wijziging_weer_gelezen(self) -> None:
        r2 = "55555555-aaaa-4bbb-8ccc-00000000000a"
        self._new_book(r2)
        self._declare(r2.upper())
        self._run()
        book = self.exact._book(r2)
        assert book is not None  # noqa: S101
        book["lines"][0]["AmountFC"] += 1.0
        self.exact.touch(r2)
        self.assertEqual(self._run().read, 1)
        self.assertFalse(self._last().matches)

    def test_boeking_zonder_stand_die_niet_te_bouwen_is_stopt_de_rest_niet(self) -> None:
        r2 = "55555555-aaaa-4bbb-8ccc-000000000004"
        self._new_book(r2)
        self._declare(r2)
        with patch(
            "orders.services.providers.exact_daily_revenue.build_list_booking",
            side_effect=AccountingSyncError("sluit niet"),
        ):
            result = self._run()
            again = self._run()
        self.assertEqual(result.not_read, "")
        self.assertIn("niet te vergelijken, geen verstuurde stand (sluit niet)", result.skipped[0])
        # Niet vastgelegd: het tijdstempel blijft staan en de boeking komt elke nacht terug.
        self.assertEqual(self._cursor().lines_since, 1)
        self.assertIn("niet te vergelijken", again.skipped[0])
        self.assertEqual(self._run().skipped, [])
        self.assertEqual(self._cursor().lines_since, self.exact.stamp)

    def test_verdwenen_vaststellen_bouwt_de_boeking_niet_op(self) -> None:
        self._run()
        line_id = self._last().line_ids[0]
        self.exact.books.clear()
        self.exact.deleted.append({"Timestamp": "99999", "EntityKey": line_id, "EntityType": 1})
        with patch(
            "orders.services.providers.exact_daily_revenue.build_list_booking",
            side_effect=AccountingSyncError("ccv zonder boekgroep"),
        ):
            result = self._run()
        self.assertEqual((result.not_read, result.skipped), ("", []))
        self.assertEqual(self._last().status, AccountingReadback.STATUS_GONE)


class RondeTweeHelperTests(ReadbackBase):
    """sent_vat_codes en waiting_to_report, direct aangeroepen."""

    def test_btw_codes_uit_de_snapshot(self) -> None:
        from orders.services.accounting_delivery_state import sent_vat_codes

        delivery = AccountingDelivery.objects.filter(tenant=self.tenant, state="arrived").get()
        self.assertEqual((sent_vat_codes(delivery) or {}).get("0.0900"), "3")

    def test_wachtend_voor_de_melding_zonder_nuldagen(self) -> None:
        from orders.models import DailyRevenue
        from orders.services.accounting_entries import record_entry
        from orders.services.accounting_list_report_delivery import waiting_to_report

        self.assertEqual(waiting_to_report(self.tenant), {})
        row = DailyRevenue.objects.create(
            tenant=self.tenant, date=DAG.replace(day=22), total_incl_vat=Decimal("0.00")
        )
        record_entry(row)
        self.assertIn(row.pk, waiting_to_report(self.tenant))
        DailyRevenue.objects.filter(pk=row.pk).update(accounting_sync_status="out_of_scope")
        self.assertEqual(waiting_to_report(self.tenant), {})


class ReadbackRondeDrieTests(VerklaarBase):
    """Koude blik ronde 3 (26 november 2026)."""

    def _gone(self) -> None:
        self._run()
        line_id = self._last().line_ids[0]
        self.exact.books.clear()
        self.exact.deleted.append({"Timestamp": "99999", "EntityKey": line_id, "EntityType": 1})

    def test_verklaarde_boeking_zonder_stand_verdwenen_komt_in_de_melding(self) -> None:
        r2 = "55555555-aaaa-4bbb-8ccc-000000000005"
        self._new_book(r2)
        self._declare(r2)
        self._run()
        self.exact.books.clear()
        self.exact.stamp += 1
        self.exact.deleted.append(
            {
                "Timestamp": str(self.exact.stamp),
                "EntityKey": self._last().line_ids[0],
                "EntityType": 1,
            }
        )
        with patch(
            "orders.services.providers.exact_daily_revenue.build_list_booking",
            side_effect=AccountingSyncError("ccv zonder boekgroep"),
        ):
            result = self._run()
        self.assertEqual(result.skipped, [])
        self.assertEqual(self._last().status, AccountingReadback.STATUS_GONE)
        self.assertIn("is verdwenen", readback_lines(self.tenant)[0])

    def test_verdwenen_van_een_vorige_poging_staat_niet_meer_in_de_melding(self) -> None:
        self._gone()
        self._run()
        self.assertIn("is verdwenen", readback_lines(self.tenant)[0])
        self._declare("26910001")
        self.assertIn("geen Exact-id", self._run().skipped[0])
        self.assertEqual(readback_lines(self.tenant), [])

    def test_nieuwe_poging_met_hetzelfde_kenmerk_wordt_een_keer_bewaard(self) -> None:
        self._run()
        self._declare(self.entry_id)
        self.assertEqual((self._run().read, self._run().read), (1, 0))

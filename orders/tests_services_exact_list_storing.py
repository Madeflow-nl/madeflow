"""Storingstests op de echte Exact-stekker, door de verzenddeur, met een nagespeeld Exact.

ADR-0021 regel 7: geen antwoord na verzenden, uitval tussen verzenden en vastleggen, twee runs,
een trage poging, een verlopen token, een wijziging tijdens het versturen. Het nagespeelde Exact
houdt een dagboek bij, weigert een dubbel nummer per boekjaar en antwoordt in de vorm uit de
proeven.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import patch

import requests
from django.core.cache import cache

from core.exceptions import AccountingSyncError
from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig, AccountingDelivery, DailyRevenue
from orders.services import accounting_delivery as door
from orders.services import accounting_delivery_state as state
from orders.services.accounting_delivery import deliver_daily_revenue
from orders.services.providers import exact_client as client
from orders.services.providers.contract import AccountingProvider
from orders.services.providers.registry import provider_for
from orders.tests_exact_fixtures import (
    DIVISION,
    GL,
    FakeResponse,
    attach_token_chain,
    rows_as_list,
    rows_as_results,
    with_setup,
)

_REQ = "orders.services.providers.exact_client.requests.request"
_STALE = "orders.services.accounting_delivery_state.STALE_AFTER"
DAG = date(2027, 3, 14)
LINES = [{"ledger_category": "8001", "rate": "0.0900", "base": "100.00", "amount": "9.00"}]


class FakeExact:
    """Een kasboek in het geheugen achter ``requests.request`` (vorm: proef 7 dec 2026).

    Exact kiest het nummer en weigert geen dubbele kasboeking: een tweede boeking met hetzelfde
    kenmerk komt in ``doubles``.
    """

    def __init__(self) -> None:
        self.books: dict[tuple[int, int], dict[str, Any]] = {}
        self.doubles: list[dict[str, Any]] = []
        self.calls: list[str] = []
        self.post_error: Exception | None = None
        self.post_lands_anyway = False
        self.hide_lookups = 0
        self.forbidden = False

    def posts(self) -> int:
        return self.calls.count("POST")

    def _all(self) -> list[dict[str, Any]]:
        return [*self.books.values(), *self.doubles]

    def request(self, method: str, url: str, **kwargs: Any) -> FakeResponse:
        self.calls.append(method if method == "POST" else url.split("/")[-1].split("?")[0])
        if self.forbidden:
            return FakeResponse(403, {"error": {"message": {"value": "Forbidden"}}})
        if method == "POST":
            return self._post(kwargs["json"])
        if "CashEntryLines" in url:
            mark = re.search(r"substringof\('(\[MF \d+\])'", url)
            assert mark is not None  # noqa: S101
            if self.hide_lookups:
                self.hide_lookups -= 1
                return rows_as_results([])
            return rows_as_results(
                [
                    {**ln, "EntryID": b["id"]}
                    for b in self._all()
                    if b.get("mark") == mark.group(1)
                    for ln in b["lines"]
                ]
            )
        if "Journals" in url:
            return rows_as_results([{"Code": "10"}])
        if "$top=1" in url:
            return rows_as_list([{"EntryID": b["id"]} for b in self._all()[:1]])
        entry_id = re.search(r"guid'([0-9a-f-]+)'", url)
        assert entry_id is not None  # noqa: S101
        found = [b for b in self._all() if b["id"] == entry_id.group(1)]
        return rows_as_results([{"EntryID": b["id"], "JournalCode": "10"} for b in found])

    def _post(self, payload: dict[str, Any]) -> FakeResponse:
        assert "EntryNumber" not in payload  # noqa: S101  (Exact nummert)
        lines = payload["CashEntryLines"]
        day = datetime.fromisoformat(lines[0]["Date"])
        mark = re.search(r"\[MF (\d+)\]", lines[0]["Description"])
        assert mark is not None  # noqa: S101
        key = (int(mark.group(1)), day.year)
        ms = int(day.replace(tzinfo=UTC).timestamp() * 1000)
        entry_id = f"33333333-aaaa-4bbb-8ccc-{len(self._all()) + 1:012d}"
        book = {
            "id": entry_id,
            "mark": mark.group(0),
            "lines": [
                {
                    "EntryID": entry_id,
                    "GLAccount": line["GLAccount"],
                    "AmountFC": float(line["AmountFC"]),
                    "AmountVATFC": None,
                    "VATCode": f"{line['VATCode']}  " if "VATCode" in line else None,
                    "Date": f"/Date({ms})/",
                    "Description": line["Description"],
                }
                for line in lines
            ],
        }
        if self.post_error is None or self.post_lands_anyway:
            if key in self.books:
                self.doubles.append(book)
            else:
                self.books[key] = book
        if self.post_error is not None:
            raise self.post_error
        return FakeResponse(201, {"d": {"EntryID": book["id"]}})


class StoringBase(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="exact",
            is_active=True,
            credentials={"division": DIVISION},
            list_from=date(2027, 1, 1),
        )
        attach_token_chain(self.config)
        with_setup(self.config)
        self.exact = FakeExact()
        patcher = patch(_REQ, side_effect=self.exact.request)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.row = DailyRevenue.objects.create(
            tenant=self.tenant,
            date=DAG,
            total_incl_vat=Decimal("109.00"),
            ledger_vat_breakdown=LINES,
            payment_breakdown=[{"method": "mollie", "amount": "109.00"}],
        )

    def _deliver(self) -> door.DeliveryResult:
        return deliver_daily_revenue(
            self.row, self.config, provider_for(self.config), origin="night_run"
        )

    def _status(self) -> tuple[str, str]:
        self.row.refresh_from_db()
        return str(self.row.accounting_sync_status), str(self.row.accounting_external_id)

    def _states(self) -> list[str]:
        rows = AccountingDelivery.objects.filter(tenant=self.tenant).order_by("pk")
        return [str(r.state) for r in rows]


class AfspraakTests(StoringBase):
    def test_de_stekker_voldoet_aan_de_afspraak_per_pakket(self) -> None:
        provider = provider_for(self.config)
        self.assertIsInstance(provider, AccountingProvider)
        self.assertTrue(provider.capabilities.daily_revenue_from_list)
        self.assertTrue(provider.capabilities.list_from_start)
        self.assertEqual(provider.list_place(self.config), (DIVISION, "10"))

    def test_de_plek_op_de_poging_is_die_van_list_place(self) -> None:
        self._deliver()
        started = AccountingDelivery.objects.get(tenant=self.tenant, state="started")
        place = provider_for(self.config).list_place(self.config)
        self.assertEqual((started.administration, started.journal), place)
        # Het boekstuknummer zoals de bakker het in Exact ziet (koude blik 6h).
        assert started.booking is not None  # noqa: S101
        self.assertEqual(started.booking["number"], f"[MF {self.row.pk}]")

    def test_boeken_en_herkansen_boekt_een_keer(self) -> None:
        self.assertEqual(self._deliver().outcome, state.ARRIVED)
        self.assertEqual(self._deliver().outcome, state.ARRIVED)
        self.assertEqual(self.exact.posts(), 1)
        boek = self.exact.books[(self.row.pk, 2027)]
        self.assertEqual(self._status(), ("synced", boek["id"]))
        bedragen = {
            (ln["GLAccount"], (ln["VATCode"] or "").strip()): ln["AmountFC"] for ln in boek["lines"]
        }
        # Kasboek: omzet de kas in, online de kas uit naar de tussenrekening.
        self.assertEqual(bedragen, {(GL["1295"], ""): -109.0, (GL["8010"], "3"): 109.0})


class StoringTests(StoringBase):
    def test_geen_antwoord_na_verzenden_is_onbekend_en_de_herkansing_vindt_hem(self) -> None:
        self.exact.post_error = requests.ReadTimeout()
        self.exact.post_lands_anyway = True
        self.assertEqual(self._deliver().outcome, state.UNKNOWN)
        self.assertEqual(self._status()[0], "failed")
        self.exact.post_error = None
        self.assertEqual(self._deliver().outcome, state.ARRIVED)
        self.assertEqual(self.exact.posts(), 1)
        self.assertEqual(self._status(), ("synced", self.exact.books[(self.row.pk, 2027)]["id"]))

    def test_geen_antwoord_en_niet_aangekomen_wordt_daarna_een_keer_geboekt(self) -> None:
        self.exact.post_error = requests.ConnectionError("verbroken")
        self.assertEqual(self._deliver().outcome, state.UNKNOWN)
        self.exact.post_error = None
        self.assertEqual(self._deliver().outcome, state.ARRIVED)
        self.assertEqual(len(self.exact.books), 1)

    def test_uitval_tussen_verzenden_en_vastleggen(self) -> None:
        with patch.object(door, "_finish", side_effect=RuntimeError("proces weg")):
            with self.assertRaises(RuntimeError):
                self._deliver()
        self.assertEqual(self._states(), ["started"])
        # Een tweede run binnen het kwartier blijft eraf en roept Exact niet aan.
        calls = len(self.exact.calls)
        self.assertEqual(self._deliver().outcome, state.BUSY)
        self.assertEqual(len(self.exact.calls), calls)
        # Daarna is de staat onbekend: de volgende poging zoekt op en vindt de boeking.
        with patch(_STALE, timedelta(0)):
            self.assertEqual(self._deliver().outcome, state.ARRIVED)
        self.assertEqual(self.exact.posts(), 1)
        self.assertEqual(self._status()[0], "synced")

    def test_twee_runs_tegelijk_de_tweede_wacht_op_de_eerste(self) -> None:
        """Exact weigert een dubbele kasboeking niet; de poging die loopt houdt de tweede weg."""
        begun = door._start(self.row, self.config, provider_for(self.config), "night_run", None)
        assert not isinstance(begun, door.DeliveryResult)  # noqa: S101
        self.assertEqual(self._deliver().outcome, state.BUSY)
        self.assertEqual(self.exact.posts(), 0)

    def test_toch_dubbel_geboekt_neemt_niets_over_en_boekt_niet_nog_eens(self) -> None:
        provider = provider_for(self.config)
        begun = door._start(self.row, self.config, provider, "night_run", None)
        assert not isinstance(begun, door.DeliveryResult)  # noqa: S101
        _started, booking = begun
        provider.post_list_booking(self.config, booking)
        provider.post_list_booking(self.config, booking)
        outcome = door._send(provider, self.config, booking)
        self.assertEqual(outcome.state, state.FAILED)
        self.assertIn("2 kasboekingen", outcome.reason)
        self.assertEqual(self.exact.posts(), 2)

    def test_trage_poging_na_aankomst_verandert_niets(self) -> None:
        begun = door._start(self.row, self.config, provider_for(self.config), "night_run", None)
        assert not isinstance(begun, door.DeliveryResult)  # noqa: S101
        traag, _booking = begun
        with patch(_STALE, timedelta(0)):
            self.assertEqual(self._deliver().outcome, state.ARRIVED)
        door._finish(self.row, self.config, traag, door._Outcome(state.UNKNOWN, "no_answer"), None)
        self.assertEqual(self._status()[0], "synced")
        self.assertEqual(self.exact.posts(), 1)

    def test_verlopen_token_is_niet_verstuurd_en_de_volgende_run_boekt(self) -> None:
        fout = AccountingSyncError("Exact Online: de koppeling is verlopen, koppel opnieuw")
        with patch.object(client, "get_headers", side_effect=fout):
            result = self._deliver()
        self.assertEqual(result.outcome, state.FAILED)
        self.assertEqual(self.exact.calls, [])
        mislukt = AccountingDelivery.objects.get(tenant=self.tenant, state="failed")
        self.assertEqual(mislukt.reason_code, "not_sent")
        self.assertEqual(self._deliver().outcome, state.ARRIVED)

    def test_wijziging_tijdens_het_versturen_boekt_wat_de_regel_zei(self) -> None:
        begun = door._start(self.row, self.config, provider_for(self.config), "night_run", None)
        assert not isinstance(begun, door.DeliveryResult)  # noqa: S101
        started, booking = begun
        # Tijdens het versturen wordt de bestelling geannuleerd: de dagomzet-rij verandert.
        DailyRevenue.objects.filter(pk=self.row.pk).update(
            total_incl_vat=Decimal("0.00"), ledger_vat_breakdown=[], payment_breakdown=[]
        )
        outcome = door._send(provider_for(self.config), self.config, booking)
        door._finish(self.row, self.config, started, outcome, None)
        boek = self.exact.books[(self.row.pk, 2027)]
        self.assertEqual(sorted(ln["AmountFC"] for ln in boek["lines"]), [-109.0, 109.0])
        self.assertEqual(self._status()[0], "synced")

    def test_geen_toegang_stopt_de_run_en_boekt_niets(self) -> None:
        self.exact.forbidden = True
        result = self._deliver()
        self.assertEqual((result.outcome, result.stop_run), (state.REFUSED, True))
        self.assertEqual(self.exact.posts(), 0)
        geweigerd = AccountingDelivery.objects.get(tenant=self.tenant, state="refused")
        self.assertEqual(geweigerd.reason_code, "access_denied")

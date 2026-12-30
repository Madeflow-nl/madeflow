"""De simulatorproef vergelijkt de echte CCV-simulator met onze nabootsing (CCV_11).

Zonder TEST-sleutel staat hier de nabootsing op de plek van de echte simulator: de proef
moet dan niets vinden, en een bewust afwijkend antwoord moet precies dat veld aanwijzen.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from django.test import SimpleTestCase

from payments.ccv_client import CcvClient
from payments.ccv_fake import SIMULATOR, FakeCcv
from payments.ccv_simulator_proef import (
    ALL_AMOUNTS,
    CANCEL_AMOUNTS,
    Observation,
    compare,
    observe_fake,
    run_case,
)
from payments.ccv_wire import CcvResponse, CcvTransportError

_SLEUTEL = "t_nepsleutel-voor-de-simulatorproef"  # noqa: S105
_START = datetime(2026, 11, 23, 9, 0, tzinfo=UTC)


class _Proef(SimpleTestCase):
    def setUp(self) -> None:
        self.ccv = FakeCcv(_SLEUTEL, start=_START)
        # De client logt elke geweigerde aanroep; dat is hier de bedoeling, geen ruis.
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)

    def waarneming(self, bedrag: int, transport: Any = None) -> Observation:
        return run_case(
            CcvClient(_SLEUTEL, transport=transport or self.ccv),
            bedrag,
            terminal_id="T-0001",
            management_system_id="MS-0001",
            wait=lambda seconden: self.ccv.advance(timedelta(seconds=seconden)),
        )


class WaarnemingTests(_Proef):
    def test_elk_simulatorbedrag_geeft_de_uitkomst_uit_de_tabel(self) -> None:
        verwacht = {
            # Een geweigerde start draagt geen kenmerk, dus er is geen uitkomst na te lezen.
            4: ("http_500", "", ""),
            5: ("accepted", "failed", "processing_error"),
            8: ("accepted", "manualintervention", ""),
            9: ("accepted", "success", ""),
            10: ("accepted", "failed", "processing_error"),
            13: ("accepted", "success", ""),
            18: ("http_400", "", ""),
            20: ("accepted", "success", ""),
        }
        for bedrag, verwachting in verwacht.items():
            with self.subTest(bedrag=bedrag):
                gezien = self.waarneming(bedrag)
                self.assertEqual(
                    (gezien.start, gezien.final_status, gezien.failure_code), verwachting
                )

    def test_vertraagde_uitkomst_en_extra_statuschecks_worden_gezien(self) -> None:
        self.assertFalse(self.waarneming(20).delayed)
        self.assertTrue(self.waarneming(9).delayed)
        self.assertGreaterEqual(self.waarneming(14).reads, 3)

    def test_dezelfde_sleutel_geeft_dezelfde_transactie(self) -> None:
        self.assertIs(self.waarneming(20).replay_same_reference, True)

    def test_afbreken_wordt_alleen_bij_de_afbreekbedragen_geprobeerd(self) -> None:
        self.assertEqual(self.waarneming(20).cancel, "")
        self.assertEqual(self.waarneming(15).cancel, "allowed")
        self.assertEqual(self.waarneming(15).final_status, "success")  # terminal reageert niet
        afgebroken = self.waarneming(17)
        self.assertEqual((afgebroken.cancel, afgebroken.final_status), ("allowed", "failed"))
        self.assertEqual(set(CANCEL_AMOUNTS), {15, 16, 17})

    def test_bonnen_en_terminalfout_staan_in_de_waarneming(self) -> None:
        gelukt = self.waarneming(20)
        self.assertIn("customer_receipt", gelukt.receipts)
        self.assertIn("journal_receipt", gelukt.receipts)
        self.assertEqual(self.waarneming(8).receipts, ())
        self.assertTrue(self.waarneming(19).terminal_error)

    def test_geen_antwoord_op_starten_is_geen_uitkomst(self) -> None:
        def stil(method: str, url: str, **kwargs: Any) -> CcvResponse:
            raise CcvTransportError("ConnectTimeout")

        gezien = self.waarneming(20, transport=stil)

        self.assertEqual((gezien.start, gezien.final_status), ("no_answer", ""))

    def test_blijft_de_uitkomst_uit_dan_stopt_de_proef_na_de_wachttijd(self) -> None:
        gezien = run_case(
            CcvClient(_SLEUTEL, transport=self.ccv),
            9,
            terminal_id="T-0001",
            wait=lambda seconden: None,  # de tijd staat stil: de uitkomst komt nooit
            max_seconds=6,
            poll_seconds=2,
        )

        self.assertEqual((gezien.final_status, gezien.timed_out), ("pending", True))

    def test_alle_bedragen_uit_de_nabootsing_doen_mee(self) -> None:
        self.assertEqual(set(ALL_AMOUNTS), set(SIMULATOR) | {20})


class VergelijkenTests(_Proef):
    def test_nabootsing_tegen_zichzelf_geeft_geen_verschillen(self) -> None:
        for bedrag in ALL_AMOUNTS:
            with self.subTest(bedrag=bedrag):
                self.assertEqual(compare(self.waarneming(bedrag), observe_fake(bedrag)), [])

    def test_afwijkend_antwoord_wijst_het_veld_aan(self) -> None:
        def anders(method: str, url: str, **kwargs: Any) -> CcvResponse:
            antwoord = self.ccv(method, url, **kwargs)
            if isinstance(antwoord.body, dict) and antwoord.body.get("status") == "failed":
                body = dict(antwoord.body, failureCode="expired")
                body["details"] = {
                    k: v
                    for k, v in dict(body.get("details") or {}).items()
                    if k != "customerReceipt"
                }
                return CcvResponse(antwoord.status_code, body)
            return antwoord

        verschillen = compare(self.waarneming(5, transport=anders), observe_fake(5))

        self.assertEqual(
            [(v.field, v.real, v.fake) for v in verschillen],
            [
                ("failure_code", "expired", "processing_error"),
                (
                    "receipts",
                    "e_journal, journal_receipt",
                    "customer_receipt, e_journal, journal_receipt",
                ),
            ],
        )

    def test_duur_en_aantal_checks_tellen_niet_als_verschil(self) -> None:
        echt = self.waarneming(20)
        langzamer = Observation(**{**echt.__dict__, "seconds": 3, "reads": echt.reads + 4})

        self.assertEqual(compare(langzamer, echt), [])

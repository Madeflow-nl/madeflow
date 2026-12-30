"""Wat een antwoord van Pin Vandaag betekent (PV_2a): transactie, fout en het echte transport.

Geen netwerk. Referenties, bonnen en foutteksten zijn verzonnen.
"""

from __future__ import annotations

from datetime import datetime
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import requests
from django.test import SimpleTestCase, override_settings

from payments.pinvandaag_wire import (
    PvResponse,
    PvTransportError,
    error_from_response,
    requests_transport,
    transaction_from_body,
    uncertain_body_error,
    unwrap,
)

_REF = "verzonnen-sleutel-0001"


class TransactieUitAntwoordTests(SimpleTestCase):
    def test_start_antwoord_geeft_transactie_en_status_started(self) -> None:
        t = transaction_from_body({"transactionId": "T-100", "status": "started"})
        self.assertEqual((t.transaction_id, t.status), ("T-100", "started"))
        self.assertTrue(t.is_live)

    def test_beide_schrijfwijzen_van_het_transactie_id(self) -> None:
        self.assertEqual(transaction_from_body({"transaction_id": "T-1"}).transaction_id, "T-1")
        self.assertEqual(transaction_from_body({"transactionId": 42}).transaction_id, "42")

    def test_status_met_bonnen(self) -> None:
        t = transaction_from_body(
            {
                "transactionId": "T-2",
                "status": "SUCCESS",
                "receipt": "KLANTBON verzonnen",
                "journalReceipt": "JOURNAAL verzonnen",
                "amount": 1250,
            }
        )
        self.assertEqual(t.status, "success")
        self.assertEqual(t.receipt, "KLANTBON verzonnen")
        self.assertEqual(t.journal_receipt, "JOURNAAL verzonnen")
        self.assertEqual(t.amount_cents, 1250)
        self.assertFalse(t.is_live)

    def test_laatste_transactie_met_eigen_referentie_tijd_en_teller(self) -> None:
        t = transaction_from_body(
            {
                "transaction_id": "T-3",
                "status": "pending",
                "own_reference": _REF,
                "created_at": "2026-11-26 14:05:00",
                "which_api": "ccv",
                "cancel_counter_ccv": "2",
            }
        )
        self.assertEqual(t.own_reference, _REF)
        self.assertEqual(t.cancel_counter, 2)
        assert t.created_at is not None
        self.assertIsNotNone(t.created_at.tzinfo)
        self.assertEqual(
            t.created_at,
            datetime(2026, 11, 26, 14, 5, tzinfo=ZoneInfo("Europe/Amsterdam")),
        )

    @override_settings(TIME_ZONE="Europe/Amsterdam")
    def test_tijd_met_zone_blijft_die_zone(self) -> None:
        t = transaction_from_body({"created_at": "2026-11-26T13:05:00+00:00"})
        assert t.created_at is not None
        self.assertEqual(t.created_at.utcoffset().total_seconds(), 0)  # type: ignore[union-attr]

    def test_onleesbare_tijd_is_none(self) -> None:
        for waarde in ("gisteren", "", None, 12):
            with self.subTest(waarde=waarde):
                self.assertIsNone(transaction_from_body({"created_at": waarde}).created_at)

    def test_onbekende_of_ontbrekende_status_is_nooit_definitief(self) -> None:
        for body in ({"status": "processing"}, {"status": None}, {}):
            with self.subTest(body=body):
                t = transaction_from_body(body)
                self.assertNotIn(t.status, {"success", "failed"})

    def test_sleutelachtige_velden_staan_niet_in_ruw(self) -> None:
        t = transaction_from_body({"status": "started", "X-API-KEY": "geheim", "apiKey": "g"})
        self.assertNotIn("X-API-KEY", t.raw)
        self.assertNotIn("apiKey", t.raw)

    def test_unwrap_leest_data_object_en_lijst(self) -> None:
        self.assertEqual(unwrap({"data": {"status": "success"}}), {"status": "success"})
        self.assertEqual(unwrap({"data": [{"status": "failed"}]}), {"status": "failed"})
        self.assertEqual(unwrap([{"status": "pending"}]), {"status": "pending"})
        self.assertIsNone(unwrap("tekst"))
        self.assertIsNone(unwrap(None))


class FoutTests(SimpleTestCase):
    def test_4xx_is_definitief(self) -> None:
        for code in (400, 401, 403, 404, 422):
            with self.subTest(code=code):
                fout = error_from_response(PvResponse(code, {"errorMsg": "ongeldig"}))
                self.assertTrue(fout.definitive)
                self.assertFalse(fout.busy)

    def test_verkeers_4xx_is_onzeker(self) -> None:
        for code in (408, 425, 429):
            with self.subTest(code=code):
                self.assertFalse(error_from_response(PvResponse(code)).definitive)

    def test_5xx_is_onzeker(self) -> None:
        for code in (500, 502, 503, 504):
            with self.subTest(code=code):
                fout = error_from_response(PvResponse(code, {"errorMsg": "Terminal busy"}))
                self.assertFalse(fout.definitive)
                self.assertFalse(fout.busy)

    def test_bezet_via_409_of_melding(self) -> None:
        for antwoord in (
            PvResponse(409),
            PvResponse(400, {"errorMsg": "Terminal is busy with another transaction"}),
            PvResponse(400, {"message": "Terminal bezet"}),
        ):
            with self.subTest(antwoord=antwoord):
                fout = error_from_response(antwoord)
                self.assertTrue(fout.definitive)
                self.assertTrue(fout.busy)

    def test_transactie_id_uit_de_fout_gaat_mee(self) -> None:
        fout = error_from_response(PvResponse(400, {"transactionId": "T-9"}))
        self.assertEqual(fout.transaction_id, "T-9")

    def test_2xx_zonder_transactie_is_onzeker(self) -> None:
        fout = uncertain_body_error(PvResponse(200, "geen json"))
        self.assertFalse(fout.definitive)


class TransportTests(SimpleTestCase):
    def test_echte_transport_doet_een_aanroep_zonder_redirects(self) -> None:
        antwoord = MagicMock(status_code=200)
        antwoord.json.return_value = {"status": "started"}
        with patch("payments.pinvandaag_wire.requests.request", return_value=antwoord) as req:
            resultaat = requests_transport(
                "POST", "https://voorbeeld.test/x", headers={"a": "b"}, json_body={}, timeout=3
            )
        self.assertEqual(resultaat.body, {"status": "started"})
        self.assertEqual(req.call_count, 1)
        self.assertIs(req.call_args.kwargs["allow_redirects"], False)

    def test_geen_json_geeft_lege_body(self) -> None:
        antwoord = MagicMock(status_code=502)
        antwoord.json.side_effect = ValueError
        with patch("payments.pinvandaag_wire.requests.request", return_value=antwoord):
            resultaat = requests_transport(
                "POST", "https://voorbeeld.test/x", headers={}, json_body=None, timeout=3
            )
        self.assertIsNone(resultaat.body)

    def test_netwerkfout_wordt_transportfout_zonder_url(self) -> None:
        with patch(
            "payments.pinvandaag_wire.requests.request",
            side_effect=requests.ConnectTimeout("https://voorbeeld.test/x?geheim"),
        ):
            with self.assertRaises(PvTransportError) as ctx:
                requests_transport(
                    "POST", "https://voorbeeld.test/x", headers={}, json_body=None, timeout=3
                )
        self.assertNotIn("geheim", str(ctx.exception))

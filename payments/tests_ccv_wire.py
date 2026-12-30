"""Wat een antwoord van CCV betekent (CCV_2a): transactie, fout en het echte transport.

Geen netwerk. Bonnen, referenties en foutteksten zijn verzonnen.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

import requests
from django.test import SimpleTestCase

from payments.ccv_wire import (
    CcvError,
    CcvResponse,
    CcvTransportError,
    error_from_response,
    requests_transport,
    transaction_from_body,
)

_REFERENTIE = "TESTREF-0001.1"


class TransactieUitAntwoordTests(SimpleTestCase):
    def test_bonnen_vlaggen_en_terminalfout_komen_uit_de_details(self) -> None:
        transactie = transaction_from_body(
            {
                "reference": _REFERENTIE,
                "status": "FAILED",
                "failureCode": "PROCESSING_ERROR",
                "amount": 12.5,
                "details": {
                    "customerReceipt": "KLANTBON\nverzonnen",
                    "merchantReceipt": "WINKELBON\nverzonnen",
                    "journalReceipt": "JOURNAAL\nverzonnen",
                    "eJournal": "E-JOURNAAL verzonnen",
                    "printCustomerReceipt": True,
                    "askCustomerIdentification": True,
                    "askCustomerSignature": False,
                    "askMerchantSignature": True,
                    "terminalError": {"failureReason": "TERMINAL_ERROR", "module": "X"},
                },
            }
        )

        self.assertEqual(
            (transactie.status, transactie.failure_code), ("failed", "processing_error")
        )
        self.assertEqual(transactie.amount, Decimal("12.5"))
        self.assertEqual(transactie.customer_receipt, "KLANTBON\nverzonnen")
        self.assertEqual(transactie.merchant_receipt, "WINKELBON\nverzonnen")
        self.assertEqual(transactie.journal_receipt, "JOURNAAL\nverzonnen")
        self.assertEqual(transactie.e_journal, "E-JOURNAAL verzonnen")
        self.assertIs(transactie.print_customer_receipt, True)
        self.assertIs(transactie.ask_customer_identification, True)
        self.assertIs(transactie.ask_customer_signature, False)
        self.assertIs(transactie.ask_merchant_signature, True)
        self.assertEqual(
            dict(transactie.terminal_error), {"failureReason": "TERMINAL_ERROR", "module": "X"}
        )

    def test_e_journal_wordt_in_beide_schrijfwijzen_gelezen(self) -> None:
        transactie = transaction_from_body({"details": {"ejournal": "klein geschreven"}})

        self.assertEqual(transactie.e_journal, "klein geschreven")

    def test_antwoord_zonder_status_is_geen_uitspraak(self) -> None:
        """Onbekend telt als levend: de status blijft leeg, nooit 'failed'."""
        transactie = transaction_from_body({"reference": _REFERENTIE})

        self.assertEqual((transactie.reference, transactie.status), (_REFERENTIE, ""))
        self.assertEqual(transactie.customer_receipt, "")
        self.assertIsNone(transactie.amount)

    def test_vreemde_veldtypes_worden_leeg_en_nooit_een_vlag(self) -> None:
        transactie = transaction_from_body(
            {
                "reference": 12,
                "status": None,
                "amount": "geen getal",
                "details": {
                    "customerReceipt": 5,
                    "askCustomerSignature": "yes",
                    "terminalError": 3,
                },
            }
        )

        self.assertEqual((transactie.reference, transactie.status), ("", ""))
        self.assertIsNone(transactie.amount)
        self.assertEqual(transactie.customer_receipt, "")
        self.assertIs(transactie.ask_customer_signature, False)
        self.assertEqual(dict(transactie.terminal_error), {})

    def test_ruwe_antwoord_staat_niet_in_de_weergave(self) -> None:
        """Bonnen kunnen een gemaskeerd kaartnummer dragen; die horen niet in een logregel."""
        transactie = transaction_from_body({"reference": _REFERENTIE, "geheim": "NIET-LOGGEN"})

        self.assertNotIn("NIET-LOGGEN", repr(transactie))


class FoutUitAntwoordTests(SimpleTestCase):
    def fout(self, status: int, body: Any = None) -> CcvError:
        with self.assertLogs("payments", "WARNING"):
            return error_from_response(CcvResponse(status, body))

    def test_foute_invoer_is_definitief(self) -> None:
        fout = self.fout(400, {"type": "input_error", "message": "veld ontbreekt", "field": "x"})

        self.assertEqual((fout.definitive, fout.busy, fout.status_code), (True, False, 400))

    def test_foute_of_verlopen_sleutel_is_definitief(self) -> None:
        self.assertIs(self.fout(401, {"type": "process_error"}).definitive, True)

    def test_onbekende_referentie_is_definitief_met_status_404(self) -> None:
        fout = self.fout(404, {"type": "input_error"})

        self.assertEqual((fout.definitive, fout.status_code), (True, 404))

    def test_verkeersfouten_in_de_4xx_reeks_zijn_onzeker(self) -> None:
        for status in (408, 409, 425, 429):
            with self.subTest(status=status):
                self.assertIs(self.fout(status, {}).definitive, False)

    def test_bezette_terminal_is_definitief_en_bezet(self) -> None:
        for body in (
            {"type": "process_error", "message": "TERMINAL_ALREADY_IN_USE"},
            {"type": "unexpected_error", "globals": [{"message": "TERMINAL_ALREADY_IN_USE"}]},
        ):
            with self.subTest(body=body):
                fout = self.fout(500, body)

                self.assertEqual((fout.definitive, fout.busy), (True, True))

    def test_bezet_in_een_4xx_antwoord_telt_niet_als_bezet(self) -> None:
        fout = self.fout(400, {"message": "TERMINAL_ALREADY_IN_USE"})

        self.assertEqual((fout.definitive, fout.busy), (True, False))

    def test_andere_serverfout_is_onzeker(self) -> None:
        for status in (500, 502, 503, 504):
            with self.subTest(status=status):
                fout = self.fout(status, {"type": "unexpected_error"})

                self.assertEqual((fout.definitive, fout.busy), (False, False))

    def test_serverfout_zonder_json_is_onzeker(self) -> None:
        for body in (None, "tekst", ["lijst"]):
            with self.subTest(body=body):
                self.assertIs(self.fout(500, body).definitive, False)

    def test_transactiereferentie_en_faalcode_komen_mee(self) -> None:
        fout = self.fout(
            504,
            {
                "type": "process_error",
                "failureCode": "PROCESSING_ERROR",
                "transactionReference": _REFERENTIE,
            },
        )

        self.assertIs(fout.definitive, False)
        self.assertEqual(fout.transaction_reference, _REFERENTIE)
        self.assertEqual(fout.failure_code, "processing_error")


class EchtTransportTests(SimpleTestCase):
    def roep(self, **afwijkend: Any) -> CcvResponse:
        return requests_transport(
            "POST",
            "https://ccv.transporttest.example/api/v1/payment",
            headers={"Authorization": "Basic geheim"},
            json_body={"amount": 1.0},
            params=afwijkend.get("params"),
            timeout=10,
        )

    def test_een_aanroep_zonder_redirects_en_met_de_tijdslimiet(self) -> None:
        antwoord = MagicMock(status_code=200, headers={"X-Test": "1"})
        antwoord.json.return_value = {"reference": _REFERENTIE}
        with patch("payments.ccv_wire.requests.request", return_value=antwoord) as verstuur:
            resultaat = self.roep(params={"reference": _REFERENTIE})

        verstuur.assert_called_once_with(
            "POST",
            "https://ccv.transporttest.example/api/v1/payment",
            headers={"Authorization": "Basic geheim"},
            json={"amount": 1.0},
            params={"reference": _REFERENTIE},
            timeout=10,
            allow_redirects=False,
        )
        self.assertEqual(resultaat.status_code, 200)
        self.assertEqual(resultaat.body, {"reference": _REFERENTIE})

    def test_antwoord_zonder_json_geeft_een_lege_inhoud(self) -> None:
        antwoord = MagicMock(status_code=502, headers={})
        antwoord.json.side_effect = ValueError("geen json")
        with patch("payments.ccv_wire.requests.request", return_value=antwoord):
            resultaat = self.roep()

        self.assertEqual((resultaat.status_code, resultaat.body), (502, None))

    def test_netwerkfout_wordt_een_transportfout_zonder_adres_of_kop(self) -> None:
        fout = requests.ConnectionError("https://ccv.transporttest.example/?sleutel=geheim")
        with (
            patch("payments.ccv_wire.requests.request", side_effect=fout),
            self.assertRaises(CcvTransportError) as ctx,
        ):
            self.roep()

        self.assertEqual(str(ctx.exception), "ConnectionError")
        self.assertNotIn("geheim", str(ctx.exception))

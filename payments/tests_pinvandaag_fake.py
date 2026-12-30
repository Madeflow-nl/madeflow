"""De nagebootste Pin Vandaag (PV_3): elk scenario via de echte client.

Geen netwerk. Alle sleutels, terminals en bedragen zijn verzonnen.
"""

from __future__ import annotations

import ast
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from django.test import SimpleTestCase

from payments.pinvandaag_client import PinVandaagClient
from payments.pinvandaag_fake import (
    START_TIMEOUT_AANGEKOMEN,
    START_TIMEOUT_NIET_AANGEKOMEN,
    FakePinVandaag,
)
from payments.pinvandaag_wire import PinVandaagError

_T = "PV-TERM-1"
_CB = "https://kassa.voorbeeld.test/api/payments/pinvandaag/callback/x/"


class Klok:
    def __init__(self) -> None:
        self.tijd = datetime(2026, 12, 5, 12, 0, tzinfo=ZoneInfo("Europe/Amsterdam"))

    def __call__(self) -> datetime:
        return self.tijd

    def verder(self, seconden: float) -> None:
        self.tijd += timedelta(seconds=seconden)


class NabootsingTests(SimpleTestCase):
    def setUp(self) -> None:
        self.klok = Klok()
        self.fake = FakePinVandaag(now=self.klok)
        self.pv = PinVandaagClient(self.fake.api_key, transport=self.fake)

    def start(self, referentie: str = "ref-1", bedrag: str = "2.50") -> str:
        return self.pv.start(
            terminal_id=_T, amount=Decimal(bedrag), own_reference=referentie, callback_url=_CB
        ).transaction_id

    def test_gelukt_met_bonnen_en_een_callback(self) -> None:
        tid = self.start()
        gelezen = self.pv.status(terminal_id=_T, transaction_id=tid)
        self.assertEqual(gelezen.status, "success")
        self.assertIn("KLANTBON", gelezen.receipt)
        self.assertIn("JOURNAAL", gelezen.journal_receipt)
        self.assertEqual(self.fake.callbacks, [(_CB, {"transactionId": tid, "status": "success"})])

    def test_geweigerd(self) -> None:
        self.fake.next_outcome = "failed"
        tid = self.start()
        self.assertEqual(self.pv.status(terminal_id=_T, transaction_id=tid).status, "failed")

    def test_eerst_pending_dan_uitkomst(self) -> None:
        self.fake.ccv_terminal = False
        self.fake.next_pending_reads = 2
        tid = self.start()
        statussen = [self.pv.status(terminal_id=_T, transaction_id=tid).status for _ in range(3)]
        self.assertEqual(statussen, ["pending", "pending", "success"])

    def test_afgebroken_via_stop_en_hooguit_drie_keer(self) -> None:
        self.fake.next_pending_reads = 99
        self.fake.stop_effective = False
        tid = self.start()
        for _ in range(3):
            self.pv.stop(terminal_id=_T, transaction_id=tid)
        with self.assertRaises(PinVandaagError) as ctx:
            self.pv.stop(terminal_id=_T, transaction_id=tid)
        self.assertTrue(ctx.exception.definitive)
        self.assertEqual(self.fake.get(tid).cancel_counter, 3)

    def test_stop_breekt_een_lopende_betaling_af(self) -> None:
        self.fake.next_pending_reads = 99
        tid = self.start()
        self.pv.stop(terminal_id=_T, transaction_id=tid)
        self.assertEqual(self.fake.get(tid).status, "failed")

    def test_tweede_start_op_een_bezette_terminal_is_bezet(self) -> None:
        self.fake.next_pending_reads = 99
        self.start("ref-1")
        with self.assertRaises(PinVandaagError) as ctx:
            self.start("ref-2")
        self.assertTrue(ctx.exception.busy)
        self.assertEqual(len(self.fake.transactions), 1)

    def test_terminal_die_een_tweede_start_aanneemt(self) -> None:
        """Voor de tripwire: wat als de echte terminal geen 'bezet' geeft."""
        self.fake.next_pending_reads = 99
        self.fake.accepts_second_start = True
        self.start("ref-1")
        self.start("ref-2")
        self.assertEqual(len(self.fake.transactions), 2)

    def test_dubbele_referentie_wordt_niet_geweigerd(self) -> None:
        """Pin Vandaag bevestigde (26 nov 2026): geen bescherming tegen dubbele referenties."""
        self.start("zelfde")
        self.pv.status(terminal_id=_T, transaction_id=self.fake.transactions[0].transaction_id)
        self.start("zelfde")
        self.assertEqual(len(self.fake.by_reference("zelfde")), 2)

    def test_timeout_bij_start_terwijl_hij_wel_aankwam(self) -> None:
        self.fake.next_start = START_TIMEOUT_AANGEKOMEN
        with self.assertRaises(PinVandaagError) as ctx:
            self.start("ref-onzeker")
        self.assertFalse(ctx.exception.definitive)
        laatste = self.pv.last_transaction(terminal_id=_T)
        assert laatste is not None
        self.assertEqual(laatste.own_reference, "ref-onzeker")

    def test_timeout_bij_start_terwijl_hij_niet_aankwam(self) -> None:
        self.start("ref-oud")
        self.pv.status(terminal_id=_T, transaction_id=self.fake.transactions[0].transaction_id)
        self.fake.next_start = START_TIMEOUT_NIET_AANGEKOMEN
        with self.assertRaises(PinVandaagError):
            self.start("ref-onzeker")
        laatste = self.pv.last_transaction(terminal_id=_T)
        assert laatste is not None
        self.assertEqual(laatste.own_reference, "ref-oud")

    def test_losse_pin_op_de_terminal_tussendoor(self) -> None:
        self.start("ref-1")
        self.klok.verder(5)
        self.fake.local_pin(_T)
        laatste = self.pv.last_transaction(terminal_id=_T)
        assert laatste is not None
        self.assertEqual(laatste.own_reference, "")
        self.assertEqual(laatste.status, "success")

    def test_afgeronde_betaling_pas_na_vertraging_in_laatste_transactie(self) -> None:
        self.fake.last_visible_after = timedelta(seconds=20)
        self.assertIsNone(self.pv.last_transaction(terminal_id=_T))
        self.start("ref-1")
        self.assertIsNone(self.pv.last_transaction(terminal_id=_T))
        self.klok.verder(21)
        laatste = self.pv.last_transaction(terminal_id=_T)
        assert laatste is not None
        self.assertEqual(laatste.own_reference, "ref-1")

    def test_ccv_status_ververst_hooguit_eens_per_30_seconden(self) -> None:
        self.fake.next_pending_reads = 1
        tid = self.start()
        self.assertEqual(self.pv.status(terminal_id=_T, transaction_id=tid).status, "pending")
        self.klok.verder(10)
        # De transactie is nu gelukt, maar de terminal geeft nog de oude stand door.
        self.assertEqual(self.pv.status(terminal_id=_T, transaction_id=tid).status, "pending")
        self.assertEqual(self.fake.get(tid).status, "success")
        self.klok.verder(25)
        self.assertEqual(self.pv.status(terminal_id=_T, transaction_id=tid).status, "success")

    def test_callback_die_niet_komt(self) -> None:
        self.fake.drop_callbacks = True
        tid = self.start()
        self.pv.status(terminal_id=_T, transaction_id=tid)
        self.assertEqual(self.fake.callbacks, [])

    def test_onbekende_terminal_is_definitief_nooit_stil_gelukt(self) -> None:
        with self.assertRaises(PinVandaagError) as ctx:
            self.pv.start(
                terminal_id="PV-ONBEKEND",
                amount=Decimal("1"),
                own_reference="r",
                callback_url=_CB,
            )
        self.assertTrue(ctx.exception.definitive)

    def test_verkeerde_sleutel_is_definitief(self) -> None:
        client = PinVandaagClient("verkeerd", transport=self.fake)
        with self.assertRaises(PinVandaagError) as ctx:
            client.last_transaction(terminal_id=_T)
        self.assertTrue(ctx.exception.definitive)
        self.assertEqual(ctx.exception.status_code, 401)


class AlleenVoorTestsTests(SimpleTestCase):
    def test_productiecode_importeert_de_nabootsing_nooit(self) -> None:
        root = Path(__file__).resolve().parent.parent
        treffers = []
        for pad in root.glob("*/**/*.py"):
            if pad.name.startswith("tests") or "/tests/" in str(pad) or "migrations" in pad.parts:
                continue
            if ".venv" in pad.parts or "node_modules" in pad.parts:
                continue
            if pad.name == "pinvandaag_fake.py":
                continue
            bron = pad.read_text(encoding="utf-8", errors="ignore")
            if "pinvandaag_fake" not in bron:
                continue
            for node in ast.walk(ast.parse(bron)):
                if isinstance(node, ast.ImportFrom) and (node.module or "").endswith(
                    "pinvandaag_fake"
                ):
                    treffers.append(str(pad.relative_to(root)))
        self.assertEqual(treffers, [])

"""De nagebootste CCV doet wat de simulatortabel van CCV belooft (CCV_2b).

Alles loopt door de echte ``CcvClient`` met de nabootsing als transport. De klok is van de
test: er wordt nergens echt gewacht.
"""

from __future__ import annotations

import base64
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from django.test import SimpleTestCase

from payments.ccv_client import CcvClient
from payments.ccv_fake import FakeCcv, FakeNotification
from payments.ccv_wire import CcvError, CcvTransaction

_SLEUTEL = "t_nepsleutel-voor-de-nabootsing"  # noqa: S105
_START = datetime(2026, 11, 23, 9, 0, tzinfo=UTC)
_TIEN_SECONDEN = timedelta(seconds=10)
_PROJECT = Path(__file__).resolve().parent.parent


class _MetNabootsing(SimpleTestCase):
    def setUp(self) -> None:
        self.ccv = FakeCcv(_SLEUTEL, start=_START)
        self.client_ccv = CcvClient(_SLEUTEL, transport=self.ccv)

    def start(self, bedrag: str, sleutel: str | None = None) -> CcvTransaction:
        return self.client_ccv.start_terminal_payment(
            amount=Decimal(bedrag),
            idempotency_reference=sleutel or str(uuid4()),
            terminal_id="T-0001",
            management_system_id="MS-0001",
        )

    def lees(self, transactie: CcvTransaction) -> CcvTransaction:
        return self.client_ccv.get_transaction(transactie.reference)

    def uitkomst(self, transactie: CcvTransaction) -> tuple[str, str]:
        gelezen = self.lees(transactie)
        return gelezen.status, gelezen.failure_code


class SimulatorBedragenTests(_MetNabootsing):
    def test_elk_gewoon_bedrag_start_als_pending_en_is_bij_lezen_gelukt(self) -> None:
        for bedrag in ("1.00", "12.50", "20.00", "1234.56", "4.50"):
            with self.subTest(bedrag=bedrag):
                transactie = self.start(bedrag)

                self.assertEqual(transactie.status, "pending")
                self.assertEqual(self.uitkomst(transactie), ("success", ""))

    def test_bedrag_4_terminal_bezet_bij_starten_en_daarna_mislukt(self) -> None:
        sleutel = str(uuid4())
        with self.assertLogs("payments", "WARNING"), self.assertRaises(CcvError) as ctx:
            self.start("4.00", sleutel)

        self.assertEqual((ctx.exception.status_code, ctx.exception.busy), (500, True))
        self.assertIs(ctx.exception.definitive, True)
        gelezen = self.client_ccv.get_transaction(self.ccv.reference_for(sleutel))
        self.assertEqual((gelezen.status, gelezen.failure_code), ("failed", "rejected"))

    def test_bedrag_5_mislukt(self) -> None:
        self.assertEqual(self.uitkomst(self.start("5.00")), ("failed", "processing_error"))

    def test_bedrag_8_uitkomst_onbekend(self) -> None:
        self.assertEqual(self.uitkomst(self.start("8.00")), ("manualintervention", ""))

    def test_bedrag_9_gelukt_na_tien_seconden(self) -> None:
        transactie = self.start("9.00")
        self.ccv.advance(timedelta(seconds=9))
        self.assertEqual(self.uitkomst(transactie), ("pending", ""))

        self.ccv.advance(timedelta(seconds=1))

        self.assertEqual(self.uitkomst(transactie), ("success", ""))

    def test_bedrag_10_mislukt_na_tien_seconden(self) -> None:
        transactie = self.start("10.00")
        self.assertEqual(self.uitkomst(transactie), ("pending", ""))

        self.ccv.advance(_TIEN_SECONDEN)

        self.assertEqual(self.uitkomst(transactie), ("failed", "processing_error"))

    def test_bedrag_11_uitkomst_onbekend_na_tien_seconden(self) -> None:
        transactie = self.start("11.00")
        self.assertEqual(self.uitkomst(transactie), ("pending", ""))

        self.ccv.advance(_TIEN_SECONDEN)

        self.assertEqual(self.uitkomst(transactie), ("manualintervention", ""))

    def test_bedrag_12_gelukt_en_zichtbaar_bij_de_statuscheck(self) -> None:
        self.assertEqual(self.uitkomst(self.start("12.00")), ("success", ""))

    def test_bedrag_13_gelukt_na_een_statuscheck(self) -> None:
        transactie = self.start("13.00")

        self.assertEqual(self.uitkomst(transactie), ("pending", ""))
        self.assertEqual(self.uitkomst(transactie), ("success", ""))

    def test_bedrag_14_gelukt_na_meerdere_statuschecks(self) -> None:
        transactie = self.start("14.00")

        self.assertEqual(self.uitkomst(transactie), ("pending", ""))
        self.assertEqual(self.uitkomst(transactie), ("pending", ""))
        self.assertEqual(self.uitkomst(transactie), ("success", ""))

    def test_bedrag_15_reageert_niet_op_afbreken_en_lukt_toch(self) -> None:
        transactie = self.start("15.00")

        self.assertIs(self.client_ccv.cancel(transactie.reference), True)
        self.assertEqual(self.uitkomst(transactie), ("pending", ""))
        self.ccv.advance(_TIEN_SECONDEN)

        self.assertEqual(self.uitkomst(transactie), ("success", ""))

    def test_bedrag_16_reageert_niet_op_afbreken_en_mislukt_uit_zichzelf(self) -> None:
        transactie = self.start("16.00")

        self.assertIs(self.client_ccv.cancel(transactie.reference), True)
        self.ccv.advance(_TIEN_SECONDEN)

        self.assertEqual(self.uitkomst(transactie), ("failed", "processing_error"))

    def test_bedrag_17_lukt_zonder_afbreken(self) -> None:
        transactie = self.start("17.00")
        self.ccv.advance(_TIEN_SECONDEN)

        self.assertEqual(self.uitkomst(transactie), ("success", ""))

    def test_bedrag_17_mislukt_als_er_wordt_afgebroken(self) -> None:
        transactie = self.start("17.00")

        self.assertIs(self.client_ccv.cancel(transactie.reference), True)
        self.assertEqual(self.uitkomst(transactie), ("pending", ""))
        self.ccv.advance(_TIEN_SECONDEN)

        self.assertEqual(self.uitkomst(transactie), ("failed", "cancelled"))

    def test_bedrag_18_invoerfout_bij_starten(self) -> None:
        sleutel = str(uuid4())
        with self.assertLogs("payments", "WARNING"), self.assertRaises(CcvError) as ctx:
            self.start("18.00", sleutel)

        self.assertEqual((ctx.exception.status_code, ctx.exception.definitive), (400, True))
        self.assertIs(ctx.exception.busy, False)
        gelezen = self.client_ccv.get_transaction(self.ccv.reference_for(sleutel))
        self.assertEqual((gelezen.status, gelezen.failure_code), ("failed", "rejected"))

    def test_bedrag_19_mislukt_met_een_terminalfout(self) -> None:
        gelezen = self.lees(self.start("19.00"))

        self.assertEqual((gelezen.status, gelezen.failure_code), ("failed", "processing_error"))
        self.assertEqual(gelezen.terminal_error["failureReason"], "TERMINAL_ERROR")

    def test_afbreken_van_een_gewone_betaling_wordt_geweigerd(self) -> None:
        """Buiten de bedragen 15, 16 en 17 weigert de nabootsing intrekken (aanname)."""
        for bedrag in ("9.00", "20.00"):
            with self.subTest(bedrag=bedrag):
                transactie = self.start(bedrag)

                self.assertIs(self.client_ccv.cancel(transactie.reference), False)

    def test_afbreken_na_de_uitkomst_wordt_geweigerd(self) -> None:
        transactie = self.start("17.00")
        self.ccv.advance(_TIEN_SECONDEN)
        self.lees(transactie)

        self.assertIs(self.client_ccv.cancel(transactie.reference), False)
        self.assertEqual(self.uitkomst(transactie), ("success", ""))


class IdempotentieTests(_MetNabootsing):
    def test_dezelfde_sleutel_geeft_dezelfde_transactie(self) -> None:
        sleutel = str(uuid4())

        eerste = self.start("9.00", sleutel)
        tweede = self.start("9.00", sleutel)

        self.assertEqual(eerste.reference, tweede.reference)

    def test_replay_na_de_wachttijd_toont_de_uitkomst(self) -> None:
        sleutel = str(uuid4())
        self.start("9.00", sleutel)
        self.ccv.advance(_TIEN_SECONDEN)

        self.assertEqual(self.start("9.00", sleutel).status, "success")

    def test_dezelfde_sleutel_met_een_ander_bedrag_is_een_invoerfout(self) -> None:
        sleutel = str(uuid4())
        self.start("9.00", sleutel)

        with self.assertLogs("payments", "WARNING"), self.assertRaises(CcvError) as ctx:
            self.start("9.50", sleutel)

        self.assertEqual((ctx.exception.status_code, ctx.exception.definitive), (400, True))

    def test_na_24_uur_geeft_dezelfde_sleutel_een_nieuwe_transactie(self) -> None:
        sleutel = str(uuid4())
        eerste = self.start("20.00", sleutel)
        self.ccv.advance(timedelta(hours=23, minutes=59))
        self.assertEqual(self.start("20.00", sleutel).reference, eerste.reference)

        self.ccv.advance(timedelta(minutes=1))

        self.assertNotEqual(self.start("20.00", sleutel).reference, eerste.reference)

    def test_een_andere_sleutel_is_een_andere_transactie(self) -> None:
        self.assertNotEqual(self.start("20.00").reference, self.start("20.00").reference)


class BonnenTests(_MetNabootsing):
    def test_gelukte_betaling_draagt_alle_bonnen_en_de_vlaggen(self) -> None:
        gelezen = self.lees(self.start("1234.56"))

        for bon in (gelezen.customer_receipt, gelezen.merchant_receipt, gelezen.journal_receipt):
            self.assertIn("NAGEBOOTSTE TERMINAL", bon)
            self.assertIn("1234.56", bon)
        self.assertIn("1234.56", gelezen.e_journal)
        self.assertIs(gelezen.print_customer_receipt, True)
        self.assertIs(gelezen.ask_customer_identification, False)
        self.assertIs(gelezen.ask_customer_signature, False)
        self.assertIs(gelezen.ask_merchant_signature, False)

    def test_lopende_betaling_draagt_nog_geen_bon(self) -> None:
        transactie = self.start("9.00")

        self.assertEqual((transactie.customer_receipt, transactie.journal_receipt), ("", ""))

    def test_geweigerde_betaling_heeft_een_bon_die_niet_vanzelf_afgedrukt_wordt(self) -> None:
        """Dossiercase L1B: na een geweigerde betaling is de bon op te vragen."""
        gelezen = self.lees(self.start("5.00"))

        self.assertIn("NIET AKKOORD", gelezen.customer_receipt)
        self.assertIs(gelezen.print_customer_receipt, False)
        self.assertEqual(gelezen.merchant_receipt, "")
        self.assertTrue(gelezen.journal_receipt)

    def test_afgebroken_betaling_heeft_geen_klantbon(self) -> None:
        """Dossiercase U1D: geen bon, en de kassa loopt gewoon door."""
        transactie = self.start("17.00")
        self.client_ccv.cancel(transactie.reference)
        self.ccv.advance(_TIEN_SECONDEN)

        gelezen = self.lees(transactie)

        self.assertEqual(gelezen.customer_receipt, "")
        self.assertTrue(gelezen.journal_receipt)

    def test_onbekende_uitkomst_draagt_geen_bon(self) -> None:
        gelezen = self.lees(self.start("8.00"))

        self.assertEqual((gelezen.customer_receipt, gelezen.journal_receipt), ("", ""))


class ToegangTests(_MetNabootsing):
    def test_foute_sleutel_krijgt_401_en_er_ontstaat_niets(self) -> None:
        vreemd = CcvClient("een-andere-sleutel", transport=self.ccv)

        with self.assertLogs("payments", "WARNING"), self.assertRaises(CcvError) as ctx:
            vreemd.start_terminal_payment(
                amount=Decimal("20.00"), idempotency_reference="sleutel-x", terminal_id="T-0001"
            )

        self.assertEqual(ctx.exception.status_code, 401)
        with self.assertRaises(KeyError):
            self.ccv.reference_for("sleutel-x")

    def test_onbekende_referentie_is_404(self) -> None:
        with self.assertLogs("payments", "WARNING"), self.assertRaises(CcvError) as ctx:
            self.client_ccv.get_transaction("BESTAAT-NIET.1")

        self.assertEqual(ctx.exception.status_code, 404)

    def test_elke_aanroep_wordt_geteld(self) -> None:
        transactie = self.start("20.00")
        self.lees(transactie)
        self.client_ccv.cancel(transactie.reference)

        self.assertEqual(
            self.ccv.requests,
            [
                ("POST", "/payment"),
                ("GET", f"/transaction/{transactie.reference}"),
                ("POST", "/cancel"),
            ],
        )


def _publieke_sleutel(jwk: dict[str, str]) -> ec.EllipticCurvePublicKey:
    def getal(waarde: str) -> int:
        return int.from_bytes(base64.urlsafe_b64decode(waarde + "=" * (-len(waarde) % 4)), "big")

    return ec.EllipticCurvePublicNumbers(
        getal(jwk["x"]), getal(jwk["y"]), ec.SECP256R1()
    ).public_key()


def _klopt(notificatie: FakeNotification, sleutel: ec.EllipticCurvePublicKey) -> bool:
    kaal = base64.b64decode(notificatie.headers["Signature"])
    handtekening = encode_dss_signature(
        int.from_bytes(kaal[:32], "big"), int.from_bytes(kaal[32:], "big")
    )
    try:
        sleutel.verify(handtekening, notificatie.body, ec.ECDSA(hashes.SHA256()))
    except InvalidSignature:
        return False
    return True


class NotificatieTests(_MetNabootsing):
    adres = "https://kassa.nabootsing.example/api/ccv/notificatie/"

    def start_met_meldingen(self, bedrag: str) -> CcvTransaction:
        return self.client_ccv.start_terminal_payment(
            amount=Decimal(bedrag),
            idempotency_reference=str(uuid4()),
            terminal_id="T-0001",
            notification_url=self.adres,
        )

    def soorten(self) -> list[tuple[str, object]]:
        return [
            (n.payload["eventType"], n.payload.get("newStatus") or n.payload["messageOrderNumber"])
            for n in self.ccv.pending_notifications()
        ]

    def test_starten_geeft_de_eerste_terminalmelding(self) -> None:
        transactie = self.start_met_meldingen("9.00")

        (melding,) = self.ccv.pending_notifications()

        self.assertEqual(melding.url, self.adres)
        self.assertEqual(melding.payload["id"], transactie.reference)
        self.assertEqual(melding.payload["eventType"], "TerminalMessageUpdate")
        self.assertEqual(melding.payload["messageOrderNumber"], 1)
        self.assertTrue(melding.payload["message"])
        self.assertEqual(self.ccv.pending_notifications(), [])

    def test_vertraagde_uitkomst_wordt_vanzelf_gemeld_met_oplopend_volgnummer(self) -> None:
        self.start_met_meldingen("9.00")
        self.assertEqual(self.soorten(), [("TerminalMessageUpdate", 1)])

        self.ccv.advance(_TIEN_SECONDEN)

        self.assertEqual(
            self.soorten(), [("TerminalMessageUpdate", 2), ("StatusChanged", "SUCCESS")]
        )

    def test_mislukte_betaling_meldt_status_en_faalcode_in_hoofdletters(self) -> None:
        self.start_met_meldingen("10.00")
        self.ccv.advance(_TIEN_SECONDEN)

        status = self.ccv.pending_notifications()[-1].payload

        self.assertEqual(
            (status["newStatus"], status["failureCode"]), ("FAILED", "PROCESSING_ERROR")
        )
        self.assertEqual((status["order"], status["attempt"]), (3, 1))

    def test_bedrag_12_gelukt_zonder_terugmelding(self) -> None:
        transactie = self.start_met_meldingen("12.00")
        self.ccv.pending_notifications()

        self.assertEqual(self.lees(transactie).status, "success")

        self.assertEqual(self.ccv.pending_notifications(), [])

    def test_zonder_aanvraag_komt_er_geen_notificatie(self) -> None:
        self.lees(self.start("20.00"))

        self.assertEqual(self.ccv.pending_notifications(), [])

    def test_handtekening_klopt_met_de_sleutel_uit_de_sleutelset(self) -> None:
        self.start_met_meldingen("9.00")
        (melding,) = self.ccv.pending_notifications()
        sleutels = self.ccv(
            "GET",
            "https://nep.example/api/v1/notifications/jwk",
            headers={},
            json_body=None,
            params=None,
            timeout=10,
        ).body["keys"]

        (jwk,) = (s for s in sleutels if s["kid"] == melding.headers["JWKkeyId"])

        self.assertEqual((jwk["kty"], jwk["crv"]), ("EC", "P-256"))
        self.assertIs(_klopt(melding, _publieke_sleutel(jwk)), True)

    def test_gewijzigde_inhoud_valideert_niet(self) -> None:
        self.start_met_meldingen("9.00")
        (melding,) = self.ccv.pending_notifications()
        vervalst = FakeNotification(
            url=melding.url,
            body=melding.body.replace(b"TerminalMessageUpdate", b"StatusChanged"),
            headers=melding.headers,
        )

        sleutel = _publieke_sleutel(self.ccv.jwk_set()["keys"][0])

        self.assertIs(_klopt(vervalst, sleutel), False)

    def test_notificatie_van_een_andere_ccv_valideert_niet(self) -> None:
        """Een andere sleutel: de handtekening klopt niet tegen onze sleutelset."""
        andere = FakeCcv(_SLEUTEL, start=_START)
        CcvClient(_SLEUTEL, transport=andere).start_terminal_payment(
            amount=Decimal("9.00"),
            idempotency_reference=str(uuid4()),
            terminal_id="T-0001",
            notification_url=self.adres,
        )
        (vreemd,) = andere.pending_notifications()

        sleutel = _publieke_sleutel(self.ccv.jwk_set()["keys"][0])

        self.assertIs(_klopt(vreemd, sleutel), False)


class AlleenVoorTestsTests(SimpleTestCase):
    def test_productiecode_importeert_de_nabootsing_niet(self) -> None:
        overtreders = [
            str(pad.relative_to(_PROJECT))
            for pad in _PROJECT.rglob("*.py")
            if not {".venv", "node_modules", ".git"} & set(pad.parts)
            and not pad.name.startswith(("tests", "test_"))
            and "tests" not in pad.parts
            and pad.name != "ccv_fake.py"
            and "ccv_fake" in pad.read_text(encoding="utf-8", errors="ignore")
        ]

        # Eén bewuste uitzondering: de simulatorproef (CCV_11) legt de echte simulator naast
        # de nabootsing en heeft haar daarvoor nodig. Ze gebruikt de nabootsing alleen als
        # vergelijking, nooit als transport voor een betaling van een bakkerij.
        self.assertEqual(overtreders, ["payments/ccv_simulator_proef.py"])

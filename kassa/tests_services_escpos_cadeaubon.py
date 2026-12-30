"""ESC/POS voor de cadeaubon: de QR-bytes, de bon zelf en het restsaldo op de klantbon."""

from __future__ import annotations

from datetime import date, datetime

from django.test import SimpleTestCase

from kassa.services.escpos import (
    Cadeaubon,
    KlantBon,
    KlantRegel,
    Profiel,
    cadeaubon,
    klantbon,
    qr_code,
)

SMAL = Profiel(tekens=32)
CODE = "7K2M-9XQP-4HTD"


def _bon(**extra: object) -> Cadeaubon:
    velden: dict[str, object] = {
        "zaaknaam": "IJssalon Voorbeeld",
        "bedrag": "25,00",
        "code": CODE,
        "uitgegeven": date(2026, 12, 5),
        "geldig_tot": None,
    }
    velden.update(extra)
    return Cadeaubon(**velden)  # type: ignore[arg-type]


class QrTests(SimpleTestCase):
    def test_qr_is_model_2_met_de_code_als_inhoud(self) -> None:
        data = qr_code(CODE)
        self.assertIn(b"\x1d(k\x04\x001A2\x00", data)  # model 2
        self.assertIn(b"\x1d(k\x03\x001C\x06", data)  # blokgrootte 6
        self.assertIn(b"\x1d(k\x03\x001E1", data)  # foutcorrectie M
        self.assertIn(b"\x1d(k\x11\x001P0" + CODE.encode("ascii"), data)  # opslaan: 14 + 3 bytes
        self.assertTrue(data.endswith(b"\x1d(k\x03\x001Q0"))  # afdrukken

    def test_qr_weigert_iets_anders_dan_gewone_tekens(self) -> None:
        with self.assertRaises(ValueError):
            qr_code("bon € 25")


class CadeaubonBonTests(SimpleTestCase):
    def test_bon_toont_zaak_bedrag_code_en_qr(self) -> None:
        data = cadeaubon(_bon(), SMAL)
        tekst = data.decode("cp858", errors="replace")
        for stuk in ("IJssalon Voorbeeld", "CADEAUBON", "25,00", CODE, "5 december 2026"):
            with self.subTest(stuk=stuk):
                self.assertIn(stuk, tekst)
        self.assertIn(qr_code(CODE), data)
        self.assertIn("In delen opmaken mag", tekst)
        self.assertIn("Onbeperkt geldig", tekst)

    def test_bon_met_een_laatste_dag_noemt_die(self) -> None:
        tekst = cadeaubon(_bon(geldig_tot=date(2028, 12, 5)), SMAL).decode("cp858", "replace")
        self.assertIn("Geldig tot en met 5 december 2028", tekst)
        self.assertNotIn("Onbeperkt geldig", tekst)

    def test_bon_eindigt_met_snijden_en_opent_geen_la(self) -> None:
        data = cadeaubon(_bon(), Profiel(tekens=48, heeft_kassalade=True))
        self.assertTrue(data.endswith(b"\x1dVB\x00"))
        self.assertNotIn(b"\x1bp", data)


class KlantbonRestsaldoTests(SimpleTestCase):
    def _klantbon(self, **extra: object) -> KlantBon:
        return KlantBon(
            zaaknaam="IJssalon Voorbeeld",
            bonnummer="K-12",
            tijd=datetime(2026, 12, 5, 14, 5),
            regels=(KlantRegel(2, "Coupe vanille", "18,50"),),
            subtotaal_excl="16,97",
            btw="1,53",
            totaal="18,50",
            betaalwijze="Cadeaubon",
            **extra,  # type: ignore[arg-type]
        )

    def test_klantbon_toont_wat_er_nog_op_de_cadeaubon_staat(self) -> None:
        bon = self._klantbon(bon_saldi=(("4HTD", "6,50"),))
        tekst = klantbon(bon, SMAL).decode("cp858", "replace")
        self.assertIn("Nog op bon ...4HTD", tekst)
        self.assertIn("6,50", tekst)

    def test_klantbon_zonder_cadeaubon_blijft_zoals_hij_was(self) -> None:
        self.assertNotIn("Nog op bon", klantbon(self._klantbon(), SMAL).decode("cp858", "replace"))

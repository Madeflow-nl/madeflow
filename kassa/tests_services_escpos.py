"""Tests voor de ESC/POS-renderer (PLAN_BONPRINTERS C3, ADR-0024 Regel 2).

De eerste twee tests leggen de bytes vast (golden): een wijziging in de opmaak moet hier bewust
meeveranderen. De rest test het profiel: codepage, snijmes, la en negatief.
"""

from __future__ import annotations

from datetime import datetime

from django.test import SimpleTestCase

from kassa.services.escpos import (
    BonRegel,
    KlantBon,
    KlantRegel,
    ProductieBon,
    Profiel,
    klantbon,
    la_puls,
    productiebon,
)

TIJD = datetime(2026, 11, 27, 14, 5)
SMAL = Profiel(tekens=32)


def _productiebon(*regels: BonRegel) -> ProductieBon:
    return ProductieBon(soort="Bar", kop="Tafel 3", medewerker="Anna", tijd=TIJD, regels=regels)


def _klantbon(**extra: str) -> KlantBon:
    return KlantBon(
        zaaknaam="Gelateria",
        bonnummer="K-12",
        tijd=TIJD,
        regels=(KlantRegel(2, "Cappuccino", "7,00"),),
        subtotaal_excl="6,42",
        btw="0,58",
        totaal="7,00",
        betaalwijze="Contant",
        **extra,  # type: ignore[arg-type]  # de tests geven alleen tekstvelden mee
    )


class ProductieBonGoldenTests(SimpleTestCase):
    def test_productiebon_bytes(self) -> None:
        bon = _productiebon(BonRegel(2, "Cappuccino", opties=("havermelk",), zonder=("suiker",)))
        lijn = b"-" * 32 + b"\n"
        verwacht = (
            b"\x1b@\x1bt\x13"
            b"\x1ba\x01\x1d!\x11BAR\nTafel 3\n\x1d!\x0014:05  Anna\n"
            b"\x1ba\x00" + lijn + b"\x1d!\x01\x1bE\x012x Cappuccino\n\x1bE\x00\x1d!\x00"
            b"   + havermelk\n"
            b"\x1dB\x01 ZONDER SUIKER \n\x1dB\x00" + lijn + b"\x1dVB\x00"
        )
        self.assertEqual(productiebon(bon, SMAL), verwacht)

    def test_klantbon_bytes(self) -> None:
        lijn = b"-" * 32 + b"\n"
        verwacht = (
            b"\x1b@\x1bt\x13"
            b"\x1ba\x01\x1bE\x01\x1d!\x01Gelateria\n\x1d!\x00\x1bE\x00"
            b"27-11-2026 14:05\nBon K-12\n\x1ba\x00"
            + lijn
            + b"2x Cappuccino"
            + b" " * 15
            + b"7,00\n"
            + lijn
            + b"\x1bE\x01\x1d!\x01TOTAAL"
            + b" " * 20
            + b"\xd5 7,00\n\x1d!\x00\x1bE\x00"
            b"Excl. btw" + b" " * 19 + b"6,42\n"
            b"Btw" + b" " * 25 + b"0,58\n"
            b"Betaald" + b" " * 18 + b"Contant\n"
            b"\x1ba\x01\nBedankt en tot ziens!\n\x1dVB\x00"
        )
        self.assertEqual(klantbon(_klantbon(), SMAL), verwacht)


class ProfielTests(SimpleTestCase):
    def test_gangen_krijgen_een_kop_en_staan_op_volgorde(self) -> None:
        uit = productiebon(
            _productiebon(BonRegel(1, "Coupe", gang=2), BonRegel(1, "Espresso", gang=1)), SMAL
        )
        self.assertLess(uit.index(b"-- Gang 1 --"), uit.index(b"Espresso"))
        self.assertLess(uit.index(b"Espresso"), uit.index(b"-- Gang 2 --"))
        self.assertLess(uit.index(b"-- Gang 2 --"), uit.index(b"Coupe"))

    def test_een_gang_krijgt_geen_kop(self) -> None:
        self.assertNotIn(b"Gang", productiebon(_productiebon(BonRegel(1, "Espresso")), SMAL))

    def test_zonder_negatief_wordt_zonder_met_sterren(self) -> None:
        profiel = Profiel(tekens=32, negatief=False)
        uit = productiebon(_productiebon(BonRegel(1, "Coupe", zonder=("noten",))), profiel)
        self.assertNotIn(b"\x1dB\x01", uit)
        self.assertIn(b"** ZONDER NOTEN **", uit)

    def test_zonder_snijmes_alleen_doorvoeren(self) -> None:
        uit = productiebon(_productiebon(BonRegel(1, "Espresso")), Profiel(snijmes=False))
        self.assertTrue(uit.endswith(b"\x1bd\x06"))
        self.assertNotIn(b"\x1dV", uit)

    def test_lange_naam_wordt_gewikkeld_binnen_de_regel(self) -> None:
        naam = "Coupe aardbei met slagroom en extra vers fruit"
        uit = productiebon(_productiebon(BonRegel(1, naam)), SMAL)
        for regel in uit.split(b"\n"):
            zichtbaar = regel.split(b"\x1d!\x00")[-1].split(b"\x1bE\x01")[-1]
            self.assertLessEqual(len(zichtbaar), 32 + 3, regel)

    def test_euroteken_per_codepage(self) -> None:
        self.assertIn(b"\xd5 7,00", klantbon(_klantbon(), Profiel(codepage="pc858")))
        self.assertIn(b"\x80 7,00", klantbon(_klantbon(), Profiel(codepage="wpc1252")))
        self.assertIn(b"EUR 7,00", klantbon(_klantbon(), Profiel(codepage="pc437")))
        self.assertTrue(
            klantbon(_klantbon(), Profiel(codepage="pc437")).startswith(b"\x1b@\x1bt\x00")
        )

    def test_onbekend_teken_wordt_vraagteken_en_breekt_niet(self) -> None:
        uit = productiebon(_productiebon(BonRegel(1, "Matcha 抹茶")), SMAL)
        self.assertIn(b"Matcha ??", uit)

    def test_la_gaat_eerst_open_bij_klantbon_als_er_een_la_is(self) -> None:
        met_la = Profiel(tekens=32, heeft_kassalade=True)
        uit = klantbon(_klantbon(), met_la, la_open=True)
        self.assertTrue(uit.startswith(b"\x1b@\x1bt\x13\x1bp\x00\x19\xfa"))

    def test_la_blijft_dicht_zonder_la_of_zonder_vraag(self) -> None:
        self.assertNotIn(b"\x1bp", klantbon(_klantbon(), SMAL, la_open=True))
        met_la = Profiel(tekens=32, heeft_kassalade=True)
        self.assertNotIn(b"\x1bp", klantbon(_klantbon(), met_la))

    def test_la_pin_5(self) -> None:
        self.assertEqual(la_puls(Profiel(heeft_kassalade=True, la_pin=1)), b"\x1bp\x01\x19\xfa")
        self.assertEqual(la_puls(Profiel()), b"")

    def test_korting_staat_als_min_regel(self) -> None:
        uit = klantbon(_klantbon(korting_label="Korting 10%", korting_bedrag="0,70"), SMAL)
        self.assertIn(b"Korting 10%", uit)
        self.assertIn(b"-0,70\n", uit)

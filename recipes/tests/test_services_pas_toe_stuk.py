"""Takken voor procentdeeg en gramdeeg (COMMIT_R6b): één of meer tests per regel-code, op
vormniveau (de controle door ``bereken`` en het werkvel volgt in R6e). Verzonnen vormen."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal as D

from django.test import SimpleTestCase

from recipes.services.calc.pas_toe import nieuwe_sleutel, pas_toe
from recipes.services.calc.pas_toe.stuk import (
    grammen,
    meel,
    nieuwe_regel,
    ongeldig,
    stuk_volgt,
    verwijder_regel,
    zet_aantal,
    zet_batch,
    zet_regel,
    zet_standaardbatch,
    zet_verlies,
)
from recipes.services.calc.pas_toe.vorm import (
    Geweigerd,
    NieuweRegel,
    RegelVorm,
    VerwijderRegel,
    Vorm,
    ZetAantal,
    ZetBatch,
    ZetRegel,
    ZetStandaardbatch,
    ZetVerlies,
)

MEEL, WATER, ZOUT = 1, 2, 3


def procentdeeg(batch: str = "1820", stuk: str | None = None) -> Vorm:
    """Meel 100 %, water 80 %, zout 2 %: 1820 g batch = 1000 g meel."""
    return Vorm(
        recept_id=1,
        tenant_id=1,
        rekenwijze="pct",
        regels=(
            RegelVorm(MEEL, 10, D("100"), True),
            RegelVorm(WATER, 11, D("80"), False, volgorde=1),
            RegelVorm(ZOUT, 12, D("2"), False, volgorde=2),
        ),
        koppels=(),
        batch_g=D(batch),
        stuk=D(stuk) if stuk else None,
        aantal=10,
        productieverlies=D("0"),
        bakverlies=D("10"),
        standaardverlies=(D("5"), D("5")),
        per_batch=False,
    )


def gramdeeg() -> Vorm:
    return replace(
        procentdeeg(batch="600"),
        rekenwijze="gram",
        regels=(RegelVorm(WATER, 11, D("400"), False), RegelVorm(ZOUT, 12, D("200"), False)),
    )


def gram_van(vorm: Vorm, sleutel: int) -> D:
    return grammen(vorm)[sleutel]


class StukTests(SimpleTestCase):
    def _ok(self, uitkomst: Vorm | Geweigerd) -> Vorm:
        self.assertIsInstance(uitkomst, Vorm, uitkomst)
        assert isinstance(uitkomst, Vorm)
        return uitkomst

    def test_G1_vast_gewicht_in_procentdeeg_wordt_procent_batch_groeit(self) -> None:
        nieuw = self._ok(pas_toe(procentdeeg(), NieuweRegel(13, "gram", D("150"))))
        self.assertEqual(nieuw.regels[-1].getal, D("15.0000"))
        self.assertEqual(nieuw.batch_g, D("1970.00"))
        self.assertEqual(meel(nieuw), D("1000"))

    def test_G3_gewicht_typen_rest_blijft_batch_groeit(self) -> None:
        nieuw = self._ok(zet_regel(procentdeeg(), ZetRegel(WATER, "gram", D("850"))))
        self.assertEqual(gram_van(nieuw, WATER), D("850"))
        self.assertEqual(gram_van(nieuw, ZOUT), D("20"))
        self.assertEqual(nieuw.batch_g, D("1870.00"))

    def test_G4_procent_typen_batch_blijft(self) -> None:
        nieuw = self._ok(zet_regel(procentdeeg(), ZetRegel(WATER, "pct", D("70"))))
        self.assertEqual(nieuw.batch_g, D("1820"))
        self.assertLess(gram_van(procentdeeg(), MEEL), gram_van(nieuw, MEEL))

    def test_G5_batch_typen_alles_naar_rato(self) -> None:
        nieuw = self._ok(zet_batch(procentdeeg(stuk="200"), ZetBatch(D("3640"))))
        self.assertEqual([r.getal for r in nieuw.regels], [D("100"), D("80"), D("2")])
        self.assertEqual(gram_van(nieuw, WATER), D("1600"))
        # Stuk volgt: 3640 x 0,90 / 10.
        self.assertEqual(nieuw.stuk, D("327.60"))
        gram = self._ok(zet_batch(gramdeeg(), ZetBatch(D("900"))))
        self.assertEqual([r.getal for r in gram.regels], [D("600.00"), D("300.00")])

    def test_G6_verlies_batch_blijft_stuk_volgt(self) -> None:
        nieuw = self._ok(zet_verlies(procentdeeg(stuk="150"), ZetVerlies(None, None)))
        self.assertEqual(nieuw.batch_g, D("1820"))
        self.assertEqual(nieuw.verlies(), (D("5"), D("5")))
        # Per stuk naar rato van de verliesfactor (R6f): 150 / 0,90 x 0,9025; deze batch past niet
        # bij 10 x 150 / 0,90, dus niet 1820 / 10 x 0,9025 = 164,26 (dat zou springen).
        self.assertEqual(nieuw.stuk, D("150.42"))
        kloppend = self._ok(  # 10 x 150 / 0,90 = 1666,67
            zet_verlies(procentdeeg(batch="1666.67", stuk="150"), ZetVerlies(None, None))
        )
        self.assertEqual(kloppend.stuk, stuk_volgt(kloppend).stuk)
        zonder_stuk = self._ok(zet_verlies(procentdeeg(), ZetVerlies(D("3"), D("4"))))
        self.assertIsNone(zonder_stuk.stuk)
        self.assertIsInstance(zet_verlies(procentdeeg(), ZetVerlies(D("-1"), None)), Geweigerd)

    def test_G8_dezelfde_waarde_verandert_niets(self) -> None:
        vorm = procentdeeg(stuk="150")
        for wijziging in (
            ZetRegel(WATER, "pct", D("80")),
            ZetRegel(WATER, "gram", D("800")),
            ZetBatch(D("1820")),
            ZetVerlies(D("0"), D("10")),
            ZetAantal(10),
        ):
            with self.subTest(wijziging=wijziging):
                self.assertEqual(pas_toe(vorm, wijziging), vorm)

    def test_V_gram_deeg_zonder_meel_elke_regel_een_gewicht(self) -> None:
        nieuw = self._ok(zet_regel(gramdeeg(), ZetRegel(ZOUT, "gram", D("250"))))
        self.assertEqual([r.getal for r in nieuw.regels], [D("400"), D("250.00")])
        self.assertEqual(nieuw.batch_g, D("650.00"))
        self.assertIsInstance(zet_regel(gramdeeg(), ZetRegel(ZOUT, "pct", D("5"))), Geweigerd)

    def test_V_meelregel_andere_regels_blijven_op_gram(self) -> None:
        nieuw = self._ok(zet_regel(procentdeeg(), ZetRegel(MEEL, "gram", D("1250"))))
        self.assertEqual(gram_van(nieuw, WATER), D("800"))
        self.assertEqual(gram_van(nieuw, ZOUT), D("20"))
        self.assertEqual([r.getal for r in nieuw.regels], [D("100"), D("64.0000"), D("1.6000")])
        self.assertEqual(nieuw.batch_g, D("2070.00"))

    def test_V_rest0_negatief_onbekend_of_leeg_weigert(self) -> None:
        vorm = procentdeeg()
        for wijziging in (
            ZetRegel(WATER, "gram", D("-5")),
            ZetRegel(99, "gram", D("5")),
            ZetRegel(WATER, "gram", D("NaN")),
            ZetRegel(WATER, "pct", D("Infinity")),
            ZetBatch(D("0")),
        ):
            with self.subTest(wijziging=wijziging):
                self.assertIsInstance(pas_toe(vorm, wijziging), Geweigerd)
        self.assertIsInstance(verwijder_regel(vorm, VerwijderRegel(MEEL)), Geweigerd)
        self.assertIsNotNone(ongeldig(D("1e12")))

    def test_Tolerantie_getypt_gewicht_komt_terug(self) -> None:
        for meel_g, gram in (("19999", "1234.56"), ("40000", "7777.77")):
            with self.subTest(meel=meel_g):
                vorm = procentdeeg(batch=str(D(meel_g) * D("1.82")))
                nieuw = self._ok(zet_regel(vorm, ZetRegel(WATER, "gram", D(gram))))
                grens = max(D("0.01"), D(meel_g) * D("0.000001"))
                self.assertLessEqual(abs(gram_van(nieuw, WATER) - D(gram)), grens)

    def test_stuk_aantal_standaardbatch_en_verwijderen(self) -> None:
        vorm = procentdeeg(stuk="150")
        # R16e: geen ZetStuk meer; de batch typen (G5) schaalt naar rato en het stuk volgt.
        batch = self._ok(zet_batch(vorm, ZetBatch(D("2426.67"))))
        self.assertEqual((batch.stuk, batch.batch_g), (D("218.40"), D("2426.67")))  # x 0,90 / 10
        aantal = self._ok(zet_aantal(vorm, ZetAantal(20)))
        self.assertEqual((aantal.stuk, aantal.batch_g), (D("150"), D("3640.00")))
        kloppend = replace(vorm, batch_g=D("1650.00"))
        self.assertEqual(self._ok(zet_aantal(kloppend, ZetAantal(20))).batch_g, D("3300.00"))
        self.assertEqual(
            self._ok(zet_standaardbatch(vorm, ZetStandaardbatch())).batch_g, D("1666.67")
        )
        zonder = self._ok(verwijder_regel(vorm, VerwijderRegel(ZOUT)))
        self.assertEqual((len(zonder.regels), zonder.batch_g), (2, D("1800.00")))
        self.assertEqual(stuk_volgt(replace(vorm, stuk=None)).stuk, None)
        self.assertEqual(nieuwe_sleutel(vorm), ("nieuw", 1))
        meelregel = self._ok(
            nieuwe_regel(vorm, NieuweRegel(14, "gram", D("500"), is_flour=True), ("nieuw", 1))
        )
        self.assertAlmostEqual(meel(meelregel), D("1500"), delta=D("0.01"))


class FijnGetyptTests(SimpleTestCase):
    """VOOR_PO 15 (besluit 1a): getypt bij N keer het recept (``fijn``, door N gedeeld)
    bewaart de gram op 0,0001 g en het percentage op 7 decimalen; bij 1x niets anders."""

    def test_gramdeeg_bewaart_de_gedeelde_gram_fijn(self) -> None:
        fijn = pas_toe(gramdeeg(), ZetRegel(ZOUT, "gram", D("10.9") / 37, fijn=True))
        assert isinstance(fijn, Vorm)
        self.assertEqual(gram_van(fijn, ZOUT), D("0.2946"))
        self.assertEqual((gram_van(fijn, ZOUT) * 37).quantize(D("0.1")), D("10.9"))
        grof = pas_toe(gramdeeg(), ZetRegel(ZOUT, "gram", D("10.9") / 37))
        assert isinstance(grof, Vorm)
        self.assertEqual(gram_van(grof, ZOUT), D("0.29"))  # bij 1x zoals altijd

    def test_een_andere_regel_bij_1x_rondt_de_fijne_niet_af(self) -> None:
        fijn = pas_toe(gramdeeg(), ZetRegel(ZOUT, "gram", D("10.9") / 37, fijn=True))
        assert isinstance(fijn, Vorm)
        daarna = pas_toe(fijn, ZetRegel(WATER, "gram", D("450")))
        assert isinstance(daarna, Vorm)
        self.assertEqual(gram_van(daarna, ZOUT), D("0.2946"))
        # Dezelfde gram nog eens fijn getypt (G8 op 0,0001 g): niets verandert.
        self.assertIs(pas_toe(fijn, ZetRegel(ZOUT, "gram", D("10.9") / 37, fijn=True)), fijn)

    def test_procentdeeg_percentage_op_7_decimalen(self) -> None:
        groot = procentdeeg(batch="182000")  # 100 kg meel: op 4 decimalen 0,1 g per 0,0001 %
        fijn = pas_toe(groot, ZetRegel(ZOUT, "gram", D("10.9") / 37, fijn=True))
        assert isinstance(fijn, Vorm)
        zout = next(r for r in fijn.regels if r.sleutel == ZOUT)
        self.assertEqual(zout.getal, D("0.0002946"))
        self.assertEqual((gram_van(fijn, ZOUT) * 37).quantize(D("0.1")), D("10.9"))

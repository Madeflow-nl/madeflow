"""Takken voor subrecepten (COMMIT_R6c): V-sub en V-kindregel. Verzonnen vormen; het lezen
(kindvormen, ``kind_info``, G7) staat in ``test_services_pas_toe_som``."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal as D

from django.test import SimpleTestCase

from recipes.services.calc.pas_toe import pas_toe, som, subrecept
from recipes.services.calc.pas_toe.vorm import (
    Geweigerd,
    KindInfo,
    KoppelVorm,
    NieuwKoppel,
    RegelVorm,
    VerwijderKoppel,
    Vorm,
    ZetKindregel,
    ZetKoppel,
    ZetRegel,
)
from recipes.tests.test_services_pas_toe_stuk import MEEL, WATER, ZOUT, gramdeeg, procentdeeg

DESEM, SUIKER, BOTER = 4, 5, 6


def met_desem(pct: str = "20") -> Vorm:
    """Procentdeeg (1000 g meel) met een desem van 20 % van het meel: 1820 + 200 = 2020 g."""
    return replace(
        procentdeeg(batch="2020"),
        koppels=(KoppelVorm(DESEM, 80, "voorbereiding", "pct", D(pct)),),
    )


def vulling(ouders: int = 1) -> tuple[Vorm, Vorm]:
    """Ouder met een vulling van 200 g (20 %); de vulling zelf: suiker 300 + boter 100 g."""
    kind = replace(
        gramdeeg(),
        recept_id=80,
        regels=(RegelVorm(SUIKER, 13, D("300"), False), RegelVorm(BOTER, 14, D("100"), False)),
        batch_g=D("400"),
    )
    ouder = replace(met_desem(), kinderen=(kind,))
    return replace(ouder, koppels=(replace(ouder.koppels[0], ouders=ouders),)), kind


def genest() -> Vorm:
    """Het kind is zelf een procentdeeg met een eigen koppel (10 % van zijn meel, 1920 g); de
    ouder neemt er 96 % van zijn meel van (960 g, schaal 0,5)."""
    kind = replace(met_desem(pct="10"), recept_id=80, batch_g=D("1920"))
    return replace(met_desem(pct="96"), batch_g=D("2780"), kinderen=(kind,))


class SubreceptTests(SimpleTestCase):
    def _ok(self, uitkomst: Vorm | Geweigerd) -> Vorm:
        self.assertIsInstance(uitkomst, Vorm, uitkomst)
        assert isinstance(uitkomst, Vorm)
        return uitkomst

    def test_V_sub_gram_in_procentdeeg_meel_blijft_batch_groeit(self) -> None:
        uit = self._ok(pas_toe(met_desem(), ZetKoppel(DESEM, "gram", D("300"))))
        self.assertEqual((uit.koppels[0].getal, uit.batch_g), (D("30.0000"), D("2120.00")))
        self.assertEqual(som.noemer(uit).quantize(D("0.01")), D("1000.00"))

    def test_V_sub_pct_in_procentdeeg_batch_blijft(self) -> None:
        uit = self._ok(subrecept.zet_koppel(met_desem(), ZetKoppel(DESEM, "pct", D("25"))))
        self.assertEqual((uit.koppels[0].getal, uit.batch_g), (D("25.0000"), D("2020")))
        self.assertEqual(pas_toe(met_desem(), ZetKoppel(DESEM, "pct", D("20"))), met_desem())

    def test_V_sub_koppel_telt_mee_als_een_regel_wijzigt(self) -> None:
        uit = self._ok(pas_toe(met_desem(), ZetRegel(WATER, "gram", D("900"))))
        self.assertEqual(uit.batch_g, D("2120.00"))
        self.assertEqual(som.gram(som.koppel_grammen(uit)[DESEM]), D("200.00"))
        # Meel in gram: de desem is 20 % van het meel en schuift mee (besluit procentdeeg;
        # bakkersproef 10 dec 2026, 2): 220 g, de batch 2020 + 100 + 20.
        meel = self._ok(pas_toe(met_desem(), ZetRegel(MEEL, "gram", D("1100"))))
        self.assertEqual(som.gram(som.koppel_grammen(meel)[DESEM]), D("220.00"))
        self.assertEqual(meel.batch_g, D("2140.00"))

    def test_V_sub_gramdeeg_een_gewicht(self) -> None:
        vorm = replace(
            gramdeeg(), batch_g=D("700"), koppels=(KoppelVorm(DESEM, 80, "overig", "gram", D(100)),)
        )
        uit = self._ok(pas_toe(vorm, ZetKoppel(DESEM, "gram", D("150"))))
        self.assertEqual((uit.koppels[0].getal, uit.batch_g), (D("150.00"), D("750.00")))
        self.assertEqual(pas_toe(vorm, ZetKoppel(DESEM, "pct", D("5"))).code, "V-gram")  # type: ignore[union-attr]
        weg = self._ok(pas_toe(vorm, VerwijderKoppel(DESEM)))
        self.assertEqual(weg.batch_g, D("600.00"))

    def test_V_sub_nieuw_koppel_en_verwijderen(self) -> None:
        info = KindInfo(81, 1, "Poolish", None, frozenset())
        uit = self._ok(
            pas_toe(met_desem(), NieuwKoppel(81, "voorbereiding", "gram", D("100"), info))
        )
        self.assertEqual((uit.koppels[-1].getal, uit.batch_g), (D("10.0000"), D("2120.00")))
        weg = self._ok(subrecept.verwijder_koppel(met_desem(), VerwijderKoppel(DESEM)))
        self.assertEqual(weg.batch_g, D("1820.00"))
        self.assertIsInstance(pas_toe(met_desem(), VerwijderKoppel(99)), Geweigerd)
        self.assertIsInstance(pas_toe(met_desem(), ZetKoppel(99, "gram", D(1))), Geweigerd)

    def test_V_sub_misbruik_andere_bakkerij_en_kring(self) -> None:
        vreemd = KindInfo(81, 2, "Vreemd", None, frozenset())
        uit = subrecept.nieuw_koppel(
            met_desem(), NieuwKoppel(81, "overig", "gram", D(1), vreemd), 9
        )
        self.assertIsInstance(uit, Geweigerd)
        kring = KindInfo(81, 1, "Kring", None, frozenset({1}))
        self.assertIsInstance(
            pas_toe(met_desem(), NieuwKoppel(81, "overig", "gram", D(1), kring)), Geweigerd
        )
        self.assertIsInstance(
            pas_toe(met_desem(), NieuwKoppel(81, "overig", "gram", D(1), None)), Geweigerd
        )

    def test_V_sub_basisdeeg_dat_zelf_een_variant_is_weigert(self) -> None:
        info = KindInfo(81, 1, "Rozijnenbol", "Wit", frozenset())
        uit = pas_toe(met_desem(), NieuwKoppel(81, "basisdeeg", "gram", D(0), info))
        self.assertEqual(getattr(uit, "code", None), "V-variant-op-variant")
        # Sinds R13a: een gewoon deeg wordt een variant (tak "Koppel aan bestaand deeg").
        uit = pas_toe(
            met_desem(),
            NieuwKoppel(81, "basisdeeg", "gram", D(0), replace(info, variant_van=None)),
        )
        self.assertIsInstance(uit, Geweigerd)  # eigen meel staat niet in "weg"

    def test_V_kindregel_gram_komt_in_de_ouder_terug(self) -> None:
        ouder, kind = vulling()
        # In de ouder weegt de suiker 150 g (schaal 0,5); 200 g typen: het kind krijgt 400 g.
        uit = self._ok(subrecept.zet_kindregel(ouder, ZetKindregel(80, SUIKER, "gram", D("200"))))
        nieuw_kind = uit.kinderen[0]
        self.assertEqual(
            (nieuw_kind.regels[0].getal, nieuw_kind.batch_g), (D("400.00"), D("500.00"))
        )
        self.assertEqual(som.gram(som.koppel_grammen(uit)[DESEM]), D("250.00"))
        self.assertEqual((uit.koppels[0].getal, uit.batch_g), (D("25.0000"), D("2070.00")))
        self.assertEqual(kind.batch_g, D("400"))

    def test_V_kindregel_gedeeld_subrecept_weigert(self) -> None:
        ouder, _ = vulling(ouders=2)
        uit = pas_toe(ouder, ZetKindregel(80, SUIKER, "gram", D("200")))
        self.assertEqual(uit, Geweigerd("V-kindregel", subrecept.GEDEELD))

    def test_V_kindregel_misbruik_geen_kind_of_andere_bakkerij(self) -> None:
        ouder, kind = vulling()
        self.assertIsInstance(pas_toe(ouder, ZetKindregel(99, SUIKER, "gram", D(1))), Geweigerd)
        vreemd = replace(ouder, kinderen=(replace(kind, tenant_id=2),))
        self.assertIsInstance(pas_toe(vreemd, ZetKindregel(80, SUIKER, "gram", D(1))), Geweigerd)
        zonder = replace(ouder, kinderen=())
        self.assertIsInstance(pas_toe(zonder, ZetKindregel(80, SUIKER, "gram", D(1))), Geweigerd)

    def test_V_kindregel_genest_subrecept_twee_lagen(self) -> None:
        ouder = genest()
        # Koppel = 960 g = de helft van het kind; water in de ouder 400 g -> 500 g typen.
        uit = self._ok(pas_toe(ouder, ZetKindregel(80, WATER, "gram", D("500"))))
        self.assertEqual(som.gram(som.koppel_grammen(uit)[DESEM]), D("1060.00"))
        self.assertEqual(uit.batch_g, D("2880.00"))
        self.assertEqual(uit.kinderen[0].batch_g, D("2120.00"))

    def test_V_kindregel_pct_in_het_kind_laat_de_ouder_staan(self) -> None:
        uit = self._ok(pas_toe(genest(), ZetKindregel(80, ZOUT, "pct", D("3"))))
        self.assertEqual(uit.batch_g, D("2780"))
        self.assertEqual(uit.kinderen[0].regels[2].getal, D("3.0000"))


class VoordeegSchuiftMeeTests(SimpleTestCase):
    """Bakkersproef 10 dec 2026 (2): in een proef bloem 799 -> 1000 g; desem bleef 96 g (9,6 %)
    en poolish 240 g (24 %). Besluit procentdeeg: een voordeeg is een % van het meel."""

    def test_meel_in_gram_houdt_het_voordeeg_op_zijn_procent(self) -> None:
        uit = pas_toe(met_desem("12"), ZetRegel(MEEL, "gram", D("1250")))
        assert not isinstance(uit, Geweigerd)
        self.assertEqual(som.gram(som.koppel_grammen(uit)[DESEM]), D("150.00"))
        self.assertEqual(uit.koppels[0].getal, D("12"))

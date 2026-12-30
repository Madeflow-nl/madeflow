"""Takken voor een variant op een basisdeeg (COMMIT_R6c): V-variant, V-variant-zm, V-variant-batch,
V-variant-op-variant en K1, K4, K5, K6 op vormniveau. Verzonnen vormen; ``som`` is de gedeelde
noemer."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal as D

from django.test import SimpleTestCase

from recipes.services.calc.pas_toe import pas_toe, som, variant
from recipes.services.calc.pas_toe.vorm import (
    Geweigerd,
    KindInfo,
    KoppelVorm,
    NieuweRegel,
    RegelVorm,
    VerwijderKoppel,
    VerwijderRegel,
    Vorm,
    ZetBasisdeeg,
    ZetBatch,
    ZetKoppel,
    ZetPerBatch,
    ZetRegel,
)
from recipes.tests.test_services_pas_toe_som import BASIS, ROZIJN, VULLING, variantvorm


def kind(
    naam: str = "Glazuur", variant_van: str | None = None, nakomelingen: tuple[int, ...] = ()
) -> KindInfo:
    return KindInfo(72, 1, naam, variant_van, frozenset(nakomelingen))


class VariantTests(SimpleTestCase):
    def _ok(self, uitkomst: Vorm | Geweigerd) -> Vorm:
        self.assertIsInstance(uitkomst, Vorm, uitkomst)
        assert isinstance(uitkomst, Vorm)
        return uitkomst

    def test_V_variant_gram_typen_basisdeeg_blijft_batch_groeit(self) -> None:
        uit = self._ok(pas_toe(variantvorm(), ZetRegel(ROZIJN, "gram", D("300"))))
        self.assertEqual(uit.regels[0].getal, D("30.0000"))
        self.assertEqual(uit.batch_g, D("2220.00"))
        self.assertEqual(som.noemer(uit).quantize(D("0.01")), D("1000.00"))

    def test_V_variant_pct_typen_basisdeeg_blijft(self) -> None:
        uit = self._ok(variant.zet_regel(variantvorm(), ROZIJN, "pct", D("25")))
        self.assertEqual(uit.batch_g, D("2170.00"))
        self.assertEqual(som.noemer(uit).quantize(D("0.01")), D("1000.00"))

    def test_V_variant_zelfde_waarde_verandert_niets(self) -> None:
        vorm = variantvorm()
        self.assertEqual(pas_toe(vorm, ZetRegel(ROZIJN, "pct", D("20"))), vorm)

    def test_V_variant_K4_getypte_vulling_blijft_als_een_andere_extra_wijzigt(self) -> None:
        uit = self._ok(variant.zet_koppel(variantvorm(), VULLING, "gram", D("2000")))
        self.assertEqual(uit.koppels[1].getal, D("200.0000"))
        uit = self._ok(pas_toe(uit, ZetRegel(ROZIJN, "gram", D("400"))))
        self.assertEqual(som.gram(som.koppel_grammen(uit)[VULLING]), D("2000.00"))

    def test_V_variant_K5_nieuw_glazuur_500_g_blijft_500_g(self) -> None:
        nul = KoppelVorm(("nieuw", 1), 72, "afwerking", "pct", D(0), volgorde=2)
        uit = self._ok(variant.nieuw_koppel(variantvorm(), nul, "gram", D("500")))
        nieuw = nul.sleutel
        self.assertEqual(uit.batch_g, D("2620.00"))
        uit = self._ok(pas_toe(uit, ZetKoppel(VULLING, "pct", D("15"))))
        self.assertEqual(som.gram(som.koppel_grammen(uit)[nieuw]), D("500.00"))

    def test_V_variant_K1_vaste_vulling_wordt_een_pct_van_het_basisdeegmeel(self) -> None:
        vast = replace(
            variantvorm(batch="2170"),
            koppels=(
                variantvorm().koppels[0],
                KoppelVorm(VULLING, 71, "afwerking", "gram", D("150"), volgorde=1),
            ),
        )
        # 2170 - 150 = 2020 = 1000 x (20 + 182) / 100: het meel is 1000 g.
        uit = self._ok(pas_toe(vast, ZetRegel(ROZIJN, "gram", D("200"))))
        self.assertEqual((uit.koppels[1].rekenwijze, uit.koppels[1].getal), ("pct", D("15.0000")))
        self.assertEqual(uit.batch_g, D("2170"))
        self.assertEqual(som.normaliseer(uit), uit)

    def test_V_variant_K6_eigen_meelregel_plus_50_g_basisdeeg_blijft(self) -> None:
        uit = self._ok(pas_toe(variantvorm(), NieuweRegel(30, "gram", D("50"), is_flour=True)))
        self.assertEqual(uit.regels[-1].getal, D("5.0000"))
        self.assertEqual(uit.batch_g, D("2170.00"))
        self.assertEqual(som.noemer(uit).quantize(D("0.01")), D("1000.00"))

    def test_V_variant_zm_pct_tegen_het_hele_basisdeeg(self) -> None:
        # Basisdeeg zonder meel: rozijnen 20 % + vulling 10 % van 1000 g basisdeeg = 1300 g.
        vorm = variantvorm(meel_per_gram=None, batch="1300")
        self.assertEqual(som.rest_pct(vorm), D(100))
        uit = self._ok(pas_toe(vorm, ZetRegel(ROZIJN, "gram", D("300"))))
        self.assertEqual((uit.regels[0].getal, uit.batch_g), (D("30.0000"), D("1400.00")))

    def test_V_variant_zm_niet_eenduidig_wordt_procent(self) -> None:
        vorm = replace(variantvorm(meel_per_gram=None, batch="1300"), rekenwijze="")
        uit = self._ok(pas_toe(vorm, ZetRegel(ROZIJN, "pct", D("30"))))
        self.assertEqual(uit.rekenwijze, "pct")

    def test_V_variant_batch_per_batch_kan_niet(self) -> None:
        uit = variant.weiger_per_batch(variantvorm(), ZetPerBatch(True))
        self.assertEqual(uit, Geweigerd("V-variant-batch", variant.PER_BATCH))
        self.assertEqual(pas_toe(variantvorm(), ZetPerBatch(True)), uit)
        self.assertEqual(pas_toe(variantvorm(), ZetPerBatch(False)), variantvorm())

    def test_V_variant_op_variant_weigert_met_de_tekst_uit_het_anker(self) -> None:
        uit = variant.weiger_variant_op_variant(kind("Rozijnenbol", "Wit"))
        self.assertEqual(
            uit,
            Geweigerd(
                "V-variant-op-variant",
                "**Rozijnenbol** is zelf een variant van **Wit**. Kies **Wit** als basisdeeg.",
            ),
        )
        self.assertIsNone(variant.weiger_variant_op_variant(kind()))

    def test_V_variant_tweede_basisdeeg_kan_niet(self) -> None:
        nul = KoppelVorm(("nieuw", 1), 72, "basisdeeg", "pct", D(0))
        self.assertIsInstance(variant.nieuw_koppel(variantvorm(), nul, "gram", D(1)), Geweigerd)

    def test_V_variant_verwijderen_basisdeeg_blijft_en_rest_kan_niet(self) -> None:
        uit = self._ok(pas_toe(variantvorm(), VerwijderRegel(ROZIJN)))
        self.assertEqual(uit.batch_g, D("1920.00"))
        self.assertEqual(variant.verwijder(variantvorm(), VULLING).batch_g, D("2020.00"))  # type: ignore[union-attr]
        self.assertIsInstance(pas_toe(variantvorm(), VerwijderKoppel(BASIS)), Geweigerd)
        self.assertIsInstance(variant.verwijder(variantvorm(), 99), Geweigerd)
        self.assertIsInstance(variant.zet_koppel(variantvorm(), BASIS, "gram", D(5)), Geweigerd)

    def test_V_variant_batch_typen_alles_naar_rato(self) -> None:
        uit = self._ok(pas_toe(variantvorm(), ZetBatch(D("4240"))))
        self.assertEqual(uit.regels[0].getal, D("20"))
        self.assertEqual(som.noemer(uit).quantize(D("0.01")), D("2000.00"))

    def _basis_gram(self, uit: Vorm) -> D:
        return som.gram(som.noemer(uit) * som.rest_pct(uit) / 100)

    def _regel_gram(self, uit: Vorm) -> D:
        return som.gram(som.noemer(uit) * (uit.regels[0].getal or D(0)) / 100)

    def test_V_variant_basisdeeg_wordt_getypt_extras_houden_gewicht(self) -> None:
        """Besluit productowner 10 dec, "2a", en 11 dec "1 ok" = a (de extra's staan naast het deeg).
        Basisdeeg 1820 g, rozijnen 20 % (200 g), vulling 100 g. 3030 g typen: het basisdeeg wordt
        3030 g, rozijnen en vulling houden hun gewicht, de batch wordt 3330 g. Tot 11 dec telden de
        rozijnen mee in het getypte getal (koude blik recepten 11 dec 2026, H1)."""
        uit = self._ok(pas_toe(variantvorm(), ZetBasisdeeg(D("3030"))))
        self.assertEqual(self._basis_gram(uit), D("3030.00"))
        self.assertEqual(self._regel_gram(uit), D("200.00"))
        self.assertEqual(som.gram(som.koppel_grammen(uit)[VULLING]), D("100.00"))
        self.assertEqual(uit.batch_g, D("3330.00"))

    def test_V_variant_basisdeeg_met_alleen_een_losse_extra(self) -> None:
        """Alleen rozijnen, geen eigen subrecept: het basisdeeg wordt wat je typt, de rozijnen
        blijven 200 g, de batch groeit (tot 11 dec was het getypte getal hier de batch)."""
        zonder = replace(variantvorm(), koppels=variantvorm().koppels[:1], batch_g=D("2020"))
        uit = self._ok(pas_toe(zonder, ZetBasisdeeg(D("3030"))))
        self.assertEqual(self._basis_gram(uit), D("3030.00"))
        self.assertEqual(self._regel_gram(uit), D("200.00"))
        self.assertEqual(uit.batch_g, D("3230.00"))

    def test_V_variant_basisdeeg_zonder_batch_met_losse_extra(self) -> None:
        """Klikproef recepten 2 (11 dec 2026), oranje 8: nog geen batch en alleen een losse extra.
        Het basisdeeg wordt wat je typt (niet de batch: 2000 typen gaf eerst basisdeeg 1910), de
        extra houdt zijn percentage, de batch groeit."""
        leeg = replace(variantvorm(), koppels=variantvorm().koppels[:1], batch_g=None)
        uit = self._ok(pas_toe(leeg, ZetBasisdeeg(D("3030"))))
        self.assertEqual(self._basis_gram(uit), D("3030.00"))
        self.assertEqual([r.getal for r in uit.regels], [r.getal for r in leeg.regels])
        self.assertGreater(self._regel_gram(uit), D("0"))
        self.assertEqual(uit.batch_g, D("3030.00") + self._regel_gram(uit))

    def test_V_variant_basisdeeg_zonder_extras_is_de_batch(self) -> None:
        """Zonder eigen regel of subrecept is het basisdeeg de batch: precies G5 (``stuk.zet_batch``)."""
        kaal = replace(
            variantvorm(), koppels=variantvorm().koppels[:1], regels=(), batch_g=D("1820")
        )
        self.assertEqual(pas_toe(kaal, ZetBasisdeeg(D("3030"))), pas_toe(kaal, ZetBatch(D("3030"))))

    def test_V_variant_basisdeeg_ongeldig_en_geen_variant(self) -> None:
        self.assertIsInstance(pas_toe(variantvorm(), ZetBasisdeeg(D("0"))), Geweigerd)
        self.assertIsInstance(pas_toe(variantvorm(), ZetBasisdeeg(D("-5"))), Geweigerd)
        self.assertIsInstance(pas_toe(variantvorm(batch="0"), ZetBasisdeeg(D("5"))), Geweigerd)
        gewoon = replace(variantvorm(), basisdeeg=None, koppels=())
        uit = pas_toe(gewoon, ZetBasisdeeg(D("5")))
        self.assertIsInstance(uit, Geweigerd)
        assert isinstance(uit, Geweigerd)
        self.assertEqual(uit.code, "V-variant-basisdeeg")

    def test_V_variant_ongeldig_en_onbekend(self) -> None:
        self.assertIsInstance(variant.zet_regel(variantvorm(), ROZIJN, "gram", D(-1)), Geweigerd)
        self.assertIsInstance(variant.zet_regel(variantvorm(), 99, "gram", D(1)), Geweigerd)
        leeg = variantvorm(batch="0")
        self.assertIsInstance(variant.zet_regel(leeg, ROZIJN, "gram", D(1)), Geweigerd)
        nul = RegelVorm(("nieuw", 1), 31, D(0), False)
        uit = self._ok(variant.nieuwe_regel(variantvorm(), nul, "pct", D("5")))
        self.assertEqual(uit.batch_g, D("2170.00"))

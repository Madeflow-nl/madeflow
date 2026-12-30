"""Rekenhulp watertemperatuur: de rekenregel als pure functie (docs/features/winkelpaginas.md)."""

from __future__ import annotations

from decimal import Decimal as D

from django.test import SimpleTestCase

from shop.forms_winkel import WatertemperatuurForm
from shop.services.watertemperatuur import (
    bereken_water,
    rekenhulp_invoer,
    voorbeelden,
    wrijving_uit_proef,
)


class BerekenWaterTests(SimpleTestCase):
    def test_vakregel(self) -> None:
        uit = bereken_water(deeg=D(24), meel=D(13), ruimte=D(20), wrijving=D(2))
        self.assertEqual(uit.water, D(37))
        self.assertEqual(uit.meldingen, [])

    def test_workshopregel_is_het_bijzondere_geval(self) -> None:
        # keuken op deegtemperatuur, geen wrijving: 2 × 24 − meel (blad Masteluin: 12 → 36)
        uit = bereken_water(deeg=D(24), meel=D(12), ruimte=D(24), wrijving=D(0))
        self.assertEqual(uit.water, D(36))

    def test_desem_gewogen_naar_aandeel(self) -> None:
        zonder = bereken_water(deeg=D(24), meel=D(18), ruimte=D(20), wrijving=D(2)).water
        met = bereken_water(
            deeg=D(24),
            meel=D(18),
            ruimte=D(20),
            wrijving=D(2),
            desem=D(16),
            desem_aandeel=D("0.25"),
        ).water
        self.assertEqual((zonder, met), (D(32), D(34)))

    def test_grenzen(self) -> None:
        koud = bereken_water(deeg=D(24), meel=D(5), ruimte=D(10), wrijving=D(2))
        self.assertEqual(koud.water, D(55))
        self.assertEqual(len(koud.meldingen), 2)  # meel buiten bereik en water te heet
        self.assertIn("help je je desem om zeep", koud.meldingen[1])
        heet = bereken_water(deeg=D(20), meel=D(35), ruimte=D(30), wrijving=D(12))
        self.assertTrue(heet.te_koud)
        self.assertIn("ijsblokjes", heet.meldingen[-1])
        rand = bereken_water(deeg=D(24), meel=D(10), ruimte=D(10), wrijving=D(2))
        self.assertEqual((rand.water, rand.meldingen), (D(50), []))

    def test_wrijving_uit_proefdeeg_en_voorbeelden(self) -> None:
        self.assertEqual(
            wrijving_uit_proef(gemeten_deeg=D(25), meel=D(18), ruimte=D(20), water=D(33)), D(4)
        )
        self.assertEqual(voorbeelden(), [(10, D(40)), (14, D(36)), (18, D(32)), (22, D(28))])


class RekenhulpInvoerTests(SimpleTestCase):
    def test_leeg_geeft_standaarden_zonder_uitkomst(self) -> None:
        invoer = rekenhulp_invoer(WatertemperatuurForm(None))
        self.assertIsNone(invoer.uitkomst)
        self.assertEqual((invoer.ruimte, invoer.deeg, invoer.kneden), (D(20), D(24), "hand"))

    def test_machine_en_eigen_wrijving(self) -> None:
        machine = rekenhulp_invoer(WatertemperatuurForm({"meel": "13", "kneden": "machine"}))
        assert machine.uitkomst is not None
        self.assertEqual(machine.uitkomst.water, D(27))
        eigen = rekenhulp_invoer(
            WatertemperatuurForm({"meel": "13", "kneden": "eigen", "wrijving": "5"})
        )
        assert eigen.uitkomst is not None
        self.assertEqual((eigen.wrijving, eigen.uitkomst.water), (D(5), D(34)))

    def test_desem_in_procenten(self) -> None:
        invoer = rekenhulp_invoer(
            WatertemperatuurForm({"meel": "18", "desem": "16", "aandeel": "25"})
        )
        assert invoer.uitkomst is not None
        self.assertEqual(invoer.uitkomst.water, D(34))

    def test_ongeldige_invoer_geen_uitkomst(self) -> None:
        for data in ({"meel": "abc"}, {"meel": "99"}, {"meel": "13", "deeg": "80"}):
            with self.subTest(data=data):
                self.assertIsNone(rekenhulp_invoer(WatertemperatuurForm(data)).uitkomst)

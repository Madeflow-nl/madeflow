"""Grammen en percentages naar buiten op de oude afronding (VOOR_PO 15, ``getal_tonen``)."""

from __future__ import annotations

from decimal import Decimal as D

from django.test import SimpleTestCase

from recipes.services.getal_tonen import als_float, als_tekst, gram_tonen, procent_tonen


class GetalTonenTests(SimpleTestCase):
    def test_bestaande_waarde_ziet_er_uit_als_voorheen(self) -> None:
        # Zoals de kolom hem na de verbreding teruggeeft, en zoals hij er vóór uitzag.
        self.assertEqual(als_tekst(gram_tonen(D("10.9000"))), "10.90")
        self.assertEqual(als_tekst(procent_tonen(D("2.1234000"))), "2.1234")
        self.assertEqual(als_float(gram_tonen(D("0.0000"))), None)
        self.assertEqual(gram_tonen(None), None)

    def test_fijne_waarde_naar_buiten_op_de_oude_afronding(self) -> None:
        # 10,9 g bij 37x: het recept bewaart 0,2946 g; naar buiten 0,29 (geen ruis).
        self.assertEqual(als_float(gram_tonen(D("0.2946"))), 0.29)
        self.assertEqual(als_tekst(procent_tonen(D("0.0044372"))), "0.0044")


class GewichtTekstTests(SimpleTestCase):
    """Een gewicht als tekst zoals het receptscherm (klikproef 9 dec, de productowner "4a"): vanaf 1000 g in
    kg met drie decimalen, daaronder hele grammen (onder 20 g op een tiende), met de komma."""

    def test_zoals_het_scherm(self) -> None:
        from django.utils import translation

        from recipes.services.getal_tonen import gewicht_tekst

        with translation.override("nl"):
            self.assertEqual(
                [gewicht_tekst(D(g)) for g in ("20600", "808.52", "10.94", "999.6", "0")],
                ["20,600 kg", "809 g", "10,9 g", "1,000 kg", "0 g"],
            )
        self.assertIsNone(gewicht_tekst(None))

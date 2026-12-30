"""Takken per batch (COMMIT_R6b, V-batch): batch en aantal liggen vast, het stuksgewicht volgt
uit de enige formule (``stuksgewicht_uit``). Verzonnen vormen."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal as D

from django.test import SimpleTestCase

from recipes.services.calc.pas_toe import pas_toe
from recipes.services.calc.pas_toe.batch import zet_aantal, zet_per_batch
from recipes.services.calc.pas_toe.vorm import (
    Geweigerd,
    NieuweRegel,
    Vorm,
    ZetAantal,
    ZetPerBatch,
    ZetStandaardbatch,
)
from recipes.tests.test_services_pas_toe_stuk import gramdeeg, procentdeeg


def per_batch(vorm: Vorm) -> Vorm:
    return replace(vorm, per_batch=True, stuk=D("163.80"))  # 1820 x 0,90 / 10


class BatchTests(SimpleTestCase):
    def test_V_batch_aantal_wijzigt_batch_blijft_stuk_volgt(self) -> None:
        nieuw = zet_aantal(per_batch(procentdeeg()), ZetAantal(20))
        assert isinstance(nieuw, Vorm)
        # 1820 x 0,90 / 20.
        self.assertEqual((nieuw.batch_g, nieuw.aantal, nieuw.stuk), (D("1820"), 20, D("81.90")))
        self.assertIsInstance(zet_aantal(per_batch(procentdeeg()), ZetAantal(0)), Geweigerd)
        self.assertIsInstance(pas_toe(per_batch(procentdeeg()), ZetStandaardbatch()), Geweigerd)

    def test_V_batch_per_batch_aan_en_uit(self) -> None:
        aan = zet_per_batch(procentdeeg(stuk="150"), ZetPerBatch(True))
        assert isinstance(aan, Vorm)
        self.assertEqual((aan.per_batch, aan.stuk, aan.batch_g), (True, D("163.80"), D("1820")))
        uit = zet_per_batch(aan, ZetPerBatch(False))
        assert isinstance(uit, Vorm)
        self.assertEqual((uit.per_batch, uit.stuk, uit.batch_g), (False, D("163.80"), D("1820")))
        self.assertEqual(zet_per_batch(aan, ZetPerBatch(True)), aan)

    def test_V_batch_gramdeeg_nieuwe_regel_batch_groeit(self) -> None:
        nieuw = pas_toe(per_batch(gramdeeg()), NieuweRegel(13, "gram", D("60")))
        assert isinstance(nieuw, Vorm)
        self.assertEqual(nieuw.batch_g, D("660.00"))
        self.assertEqual(nieuw.stuk, D("59.40"))  # 660 x 0,90 / 10

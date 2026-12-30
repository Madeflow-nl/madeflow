"""WinkelDichtForm: alleen de drie bekende acties."""

from __future__ import annotations

from django.test import SimpleTestCase

from core.forms_winkel_dicht import WinkelDichtForm


class WinkelDichtFormTests(SimpleTestCase):
    def test_bekende_acties(self) -> None:
        for actie in ("dicht", "open", "nieuwe_link"):
            with self.subTest(actie=actie):
                self.assertTrue(WinkelDichtForm({"actie": actie}).is_valid())

    def test_onbekend_of_leeg(self) -> None:
        for actie in ("", "alles_weg"):
            with self.subTest(actie=actie):
                self.assertFalse(WinkelDichtForm({"actie": actie}).is_valid())

"""Formuliertests voor de Exact Online-koppeling."""

from __future__ import annotations

from core.test_base import MadeFlowTestCase
from orders.forms_accounting_setup import ExactDivisionForm


class ExactDivisionFormTest(MadeFlowTestCase):
    def test_administratienummer_is_geldig(self) -> None:
        form = ExactDivisionForm({"division": " 100200 "}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["division"], "100200")

    def test_leeg_of_niet_numeriek_wordt_geweigerd(self) -> None:
        for waarde in ("", "abc", "x' or 1 eq 1", "100200; drop"):
            with self.subTest(waarde=waarde):
                form = ExactDivisionForm({"division": waarde}, tenant=self.tenant)
                self.assertFalse(form.is_valid())

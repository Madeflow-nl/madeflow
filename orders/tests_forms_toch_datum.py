"""TochDatumForm: de doorzetdatum na een capaciteitsweigering op de orderdetail."""

from __future__ import annotations

from datetime import date

from core.test_base import MadeFlowTestCase
from orders.forms import TochDatumForm


class TochDatumFormTest(MadeFlowTestCase):
    def test_valid_datum(self) -> None:
        form = TochDatumForm({"toch_datum": "2026-11-27"})
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["toch_datum"], date(2026, 11, 27))

    def test_invalid_rommel(self) -> None:
        self.assertFalse(TochDatumForm({"toch_datum": "morgen'; DROP"}).is_valid())

    def test_invalid_leeg(self) -> None:
        self.assertFalse(TochDatumForm({}).is_valid())

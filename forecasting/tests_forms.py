from __future__ import annotations

from core.test_base import MadeFlowTestCase
from forecasting.forms import ForecastQueryForm


class ForecastQueryFormTests(MadeFlowTestCase):
    def test_lege_form_is_geldig(self) -> None:
        self.assertTrue(ForecastQueryForm({}).is_valid())

    def test_alleen_from_is_geldig(self) -> None:
        self.assertTrue(ForecastQueryForm({"date_from": "2026-04-01"}).is_valid())

    def test_from_na_to_is_ongeldig(self) -> None:
        form = ForecastQueryForm({"date_from": "2026-04-10", "date_to": "2026-04-01"})
        self.assertFalse(form.is_valid())

    def test_ongeldige_datum_is_ongeldig(self) -> None:
        self.assertFalse(ForecastQueryForm({"date_from": "geen-datum"}).is_valid())

"""CopyStockForm: de buitendeur van kopieer extra's.

Vandaag = wo 6 mei 2026 (FrozenTimeMixin).
"""

from __future__ import annotations

from datetime import date

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from production.forms import CopyStockForm

GISTEREN = date(2026, 5, 5)
VANDAAG = date(2026, 5, 6)
MORGEN = date(2026, 5, 7)


class CopyStockFormTests(FrozenTimeMixin, MadeFlowTestCase):
    def _form(self, bron: date, doel: date) -> CopyStockForm:
        return CopyStockForm(
            {"source_date": bron.isoformat(), "target_date": doel.isoformat()}, tenant=self.tenant
        )

    def test_gisteren_naar_morgen_mag(self) -> None:
        self.assertTrue(self._form(GISTEREN, MORGEN).is_valid())

    def test_vandaag_naar_morgen_mag(self) -> None:
        self.assertTrue(self._form(VANDAAG, MORGEN).is_valid())

    def test_bron_gelijk_aan_doel_weigert(self) -> None:
        form = self._form(VANDAAG, VANDAAG)
        self.assertFalse(form.is_valid())
        self.assertIn("andere dag", str(form.errors))

    def test_bron_in_de_toekomst_weigert(self) -> None:
        self.assertIn("source_date", self._form(MORGEN, date(2026, 5, 8)).errors)

    def test_doel_in_het_verleden_weigert(self) -> None:
        self.assertIn("target_date", self._form(date(2026, 5, 4), GISTEREN).errors)

    def test_ontbrekende_velden_weigeren(self) -> None:
        form = CopyStockForm({}, tenant=self.tenant)
        self.assertEqual(set(form.errors), {"source_date", "target_date"})

"""MatrixDagForm: ``?dag=`` op de productiematrix (dagpijlen over de weekgrens)."""

from __future__ import annotations

from datetime import date

from django.test import SimpleTestCase

from production.forms import MatrixDagForm


class MatrixDagFormTests(SimpleTestCase):
    def test_geldige_dag(self) -> None:
        form = MatrixDagForm({"dag": "2026-10-05"})
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["dag"], date(2026, 10, 5))

    def test_leeg_is_geen_selectie(self) -> None:
        form = MatrixDagForm({})
        self.assertTrue(form.is_valid())
        self.assertIsNone(form.cleaned_data["dag"])

    def test_rommel_is_ongeldig(self) -> None:
        self.assertFalse(MatrixDagForm({"dag": "05-10-2026"}).is_valid())
        self.assertFalse(MatrixDagForm({"dag": "1;DROP TABLE"}).is_valid())

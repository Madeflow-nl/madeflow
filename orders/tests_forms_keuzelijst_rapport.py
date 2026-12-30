"""Form van het rapport per keuzelijst (PLAN_KEUZELIJSTEN COMMIT_30)."""

from __future__ import annotations

from django.test import SimpleTestCase

from orders.views.reports_data_api import KeuzelijstRapportForm


class KeuzelijstRapportFormTests(SimpleTestCase):
    def test_leeg_mag(self) -> None:
        form = KeuzelijstRapportForm({})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertIsNone(form.cleaned_data["lijst"])

    def test_vormfouten(self) -> None:
        for data in ({"lijst": "abc"}, {"lijst": "0"}, {"period": "eeuw"}, {"offset": "5"}):
            with self.subTest(data=data):
                self.assertFalse(KeuzelijstRapportForm(data).is_valid())

"""VastlegtijdForm: het vastlegmoment van een bereidingsdag uit de deegpotten."""

from __future__ import annotations

from datetime import time

from core.test_base import TwoTenantTestCase
from production.forms import VastlegtijdForm
from production.models import Weekdag


class VastlegtijdFormTests(TwoTenantTestCase):
    def test_geldige_invoer(self) -> None:
        form = VastlegtijdForm(
            {"bereidingsweekdag": str(Weekdag.VRIJDAG), "vastlegtijd": "05:30"},
            tenant=self.tenant,
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["bereidingsweekdag"], Weekdag.VRIJDAG)
        self.assertEqual(form.cleaned_data["vastlegtijd"], time(5, 30))

    def test_weigert_onzin(self) -> None:
        form = VastlegtijdForm(
            {"bereidingsweekdag": "9", "vastlegtijd": "laat"}, tenant=self.tenant
        )
        self.assertFalse(form.is_valid())
        self.assertIn("bereidingsweekdag", form.errors)
        self.assertIn("vastlegtijd", form.errors)

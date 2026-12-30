"""BestelprocessForm: dag kiezen bij bezorgen en verzenddagen (verzenden per post)."""

from __future__ import annotations

from core.test_base import MadeFlowTestCase
from orders.forms import BestelprocessForm


class BestelprocessVerzendenFormTests(MadeFlowTestCase):
    def _form(self, data: dict[str, object]) -> BestelprocessForm:
        return BestelprocessForm(data, tenant=self.tenant)

    def test_ontbrekend_is_ongewijzigd_niet_uit(self) -> None:
        form = self._form({})
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["bezorgdag_kiezen"], "")
        self.assertFalse(form.cleaned_data["verzenden_kaart"])

    def test_versturen_met_dagen_geldig(self) -> None:
        form = self._form(
            {"bezorgdag_kiezen": "versturen", "verzenden_kaart": "1", "verzenddagen": ["1", "3"]}
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["verzenddagen"], [1, 3])

    def test_versturen_zonder_dagen_fout(self) -> None:
        form = self._form({"bezorgdag_kiezen": "versturen", "verzenden_kaart": "1"})
        self.assertFalse(form.is_valid())
        self.assertEqual(form.errors["verzenddagen"], ["Kies minstens één verzenddag."])

    def test_kiezen_zonder_dagen_mag(self) -> None:
        form = self._form({"bezorgdag_kiezen": "kiezen", "verzenden_kaart": "1"})
        self.assertTrue(form.is_valid(), form.errors)

    def test_ongeldige_dag_geweigerd(self) -> None:
        for dag in ("0", "8", "ma"):
            with self.subTest(dag=dag):
                form = self._form({"verzenden_kaart": "1", "verzenddagen": [dag]})
                self.assertFalse(form.is_valid())
                self.assertIn("verzenddagen", form.errors)

    def test_onbekende_keuze_geweigerd(self) -> None:
        form = self._form({"bezorgdag_kiezen": "drone"})
        self.assertFalse(form.is_valid())
        self.assertIn("bezorgdag_kiezen", form.errors)

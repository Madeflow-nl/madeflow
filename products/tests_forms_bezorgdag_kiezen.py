"""PriceCategoryForm: dag kiezen bij bezorgen per klantgroep (verzenden per post)."""

from __future__ import annotations

from typing import Any

from core.test_base import MadeFlowTestCase
from products.forms import PriceCategoryForm


class PriceCategoryBezorgdagKiezenTests(MadeFlowTestCase):
    def _form(self, **extra: Any) -> PriceCategoryForm:
        data: dict[str, Any] = {"name": "Horeca", "display_order": "0", "fulfilment_mode": ""}
        data.update(extra)
        return PriceCategoryForm(data, tenant=self.tenant)

    def test_leeg_is_none(self) -> None:
        form = self._form(bezorgdag_kiezen="")
        self.assertTrue(form.is_valid(), form.errors)
        self.assertIsNone(form.cleaned_data["bezorgdag_kiezen"])

    def test_ja_en_nee(self) -> None:
        for waarde, verwacht in (("ja", True), ("nee", False)):
            with self.subTest(waarde=waarde):
                form = self._form(bezorgdag_kiezen=waarde)
                self.assertTrue(form.is_valid(), form.errors)
                self.assertIs(form.cleaned_data["bezorgdag_kiezen"], verwacht)

    def test_opslaan_bewaart_nee(self) -> None:
        form = self._form(bezorgdag_kiezen="nee")
        self.assertTrue(form.is_valid(), form.errors)
        categorie = form.save(commit=False)
        categorie.tenant = self.tenant
        categorie.save()
        categorie.refresh_from_db()
        self.assertIs(categorie.bezorgdag_kiezen, False)

    def test_onbekende_waarde_geweigerd(self) -> None:
        form = self._form(bezorgdag_kiezen="misschien")
        self.assertFalse(form.is_valid())
        self.assertIn("bezorgdag_kiezen", form.errors)

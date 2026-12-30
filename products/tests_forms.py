"""Dedicated form tests for products forms."""

from __future__ import annotations

from datetime import time
from typing import Any

from core.test_base import MadeFlowTestCase
from recipes.models import Recipe

from .forms import PriceCategoryActionForm, PriceCategoryForm, ReceptVoorafForm


class PriceCategoryActionFormTests(MadeFlowTestCase):
    def test_valid_integer_category_id(self) -> None:
        form = PriceCategoryActionForm({"category_id": "5"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["category_id"], 5)

    def test_invalid_missing_category_id(self) -> None:
        form = PriceCategoryActionForm({}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("category_id", form.errors)

    def test_include_variants_defaults_false(self) -> None:
        """Zonder checkbox: include_variants coerced naar False (BooleanField required=False).

        NB: een BooleanField(required=False) heeft geen invalid-pad; de
        invalid-assertie voor deze form blijft test_invalid_missing_category_id.
        """
        form = PriceCategoryActionForm({"category_id": "5"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertFalse(form.cleaned_data["include_variants"])

    def test_include_variants_checkbox_on_is_true(self) -> None:
        form = PriceCategoryActionForm(
            {"category_id": "5", "include_variants": "on"}, tenant=self.tenant
        )
        self.assertTrue(form.is_valid())
        self.assertTrue(form.cleaned_data["include_variants"])


class PriceCategoryFormCutoffTests(MadeFlowTestCase):
    """Cutoff-velden op de klantgroep-form (COMMIT_5)."""

    def _data(self, **overrides: Any) -> dict[str, Any]:
        data: dict[str, Any] = {
            "name": "Zakelijk",
            "display_order": "0",
            "fulfilment_mode": "",
        }
        data.update(overrides)
        return data

    def test_cutoff_time_valid_parses_hhmm(self) -> None:
        form = PriceCategoryForm(self._data(cutoff_time="18:00"), tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["cutoff_time"], time(18, 0))

    def test_order_cutoff_days_coerces_to_int(self) -> None:
        form = PriceCategoryForm(self._data(order_cutoff_days="3"), tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["order_cutoff_days"], 3)

    def test_empty_cutoff_fields_are_none(self) -> None:
        form = PriceCategoryForm(self._data(), tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertIsNone(form.cleaned_data["cutoff_time"])
        self.assertIsNone(form.cleaned_data["order_cutoff_days"])

    def test_order_cutoff_days_above_cap_invalid(self) -> None:
        form = PriceCategoryForm(self._data(order_cutoff_days="8"), tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("order_cutoff_days", form.errors)


class ReceptVoorafFormTests(MadeFlowTestCase):
    """?recept=<id> op het nieuwe-productformulier: alleen een actief recept van deze bakkerij."""

    def setUp(self) -> None:
        super().setUp()
        self.recept = Recipe.objects.create(tenant=self.tenant, name="Bolletjesdeeg")

    def test_form_gearchiveerd_recept_niet(self) -> None:
        self.recept.is_active = False
        self.recept.save(update_fields=["is_active"])
        form = ReceptVoorafForm({"recept": str(self.recept.pk)}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertIsNone(form.cleaned_data["recept"])

    def test_form_geeft_het_recept(self) -> None:
        form = ReceptVoorafForm({"recept": str(self.recept.pk)}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["recept"], self.recept)
        self.assertFalse(ReceptVoorafForm({"recept": "0"}, tenant=self.tenant).is_valid())

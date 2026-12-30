"""Dedicated tests voor BestelprocessForm (afgesplitst van tests_forms.py)."""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from orders.forms import BestelprocessForm, ShippingFeeForm


class BestelprocessFormTests(MadeFlowTestCase):
    def test_valid_minimal(self) -> None:
        form = BestelprocessForm({}, tenant=self.tenant)
        self.assertTrue(form.is_valid())

    def test_selfservice_pickup_enabled_checked(self) -> None:
        form = BestelprocessForm({"selfservice_pickup_enabled": "on"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertTrue(form.cleaned_data["selfservice_pickup_enabled"])

    def test_selfservice_pickup_enabled_absent_is_false(self) -> None:
        form = BestelprocessForm({}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertFalse(form.cleaned_data["selfservice_pickup_enabled"])

    def test_recurring_order_advance_days_valid(self) -> None:
        form = BestelprocessForm({"recurring_order_advance_days": "14"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["recurring_order_advance_days"], 14)

    def test_require_payment_before_processing_checked(self) -> None:
        form = BestelprocessForm({"require_payment_before_processing": "on"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertTrue(form.cleaned_data["require_payment_before_processing"])

    def test_require_payment_before_processing_absent_is_false(self) -> None:
        form = BestelprocessForm({}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertFalse(form.cleaned_data["require_payment_before_processing"])

    def test_extra_telt_in_limiet_checked(self) -> None:
        form = BestelprocessForm({"extra_telt_in_limiet": "on"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertTrue(form.cleaned_data["extra_telt_in_limiet"])

    def test_extra_telt_in_limiet_absent_is_false(self) -> None:
        form = BestelprocessForm({}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertFalse(form.cleaned_data["extra_telt_in_limiet"])

    def test_recurring_order_advance_days_below_min_invalid(self) -> None:
        # 0 is ongeldig (min=1) want anders verschijnt order pas op pickup-dag
        form = BestelprocessForm({"recurring_order_advance_days": "0"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("recurring_order_advance_days", form.errors)

    def test_recurring_order_advance_days_above_max_invalid(self) -> None:
        # 31 is ongeldig (max=30)
        form = BestelprocessForm({"recurring_order_advance_days": "31"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("recurring_order_advance_days", form.errors)


class BestelprocesBedragveldenTests(MadeFlowTestCase):
    """De drie geldvelden nemen punt en komma aan; een punt met drie cijfers is een duizendtal."""

    VELDEN = (
        (BestelprocessForm, "free_shipping_threshold"),
        (BestelprocessForm, "minimum_order_amount"),
        (ShippingFeeForm, "shipping_fee_amount"),
    )

    def test_punt_komma_en_duizendtal(self) -> None:
        gevallen = (("50,00", "50"), ("50.00", "50"), ("1.128", "1128"), ("1.128,55", "1128.55"))
        for form_class, veld in self.VELDEN:
            for invoer, verwacht in gevallen:
                with self.subTest(veld=veld, invoer=invoer):
                    form = form_class({veld: invoer}, tenant=self.tenant)
                    self.assertTrue(form.is_valid(), form.errors)
                    self.assertEqual(form.cleaned_data[veld], Decimal(verwacht))

    def test_leeg_blijft_leeg(self) -> None:
        for form_class, veld in self.VELDEN:
            with self.subTest(veld=veld):
                form = form_class({veld: ""}, tenant=self.tenant)
                self.assertTrue(form.is_valid(), form.errors)
                self.assertIsNone(form.cleaned_data[veld])

    def test_kapot_negatief_of_te_veel_decimalen_geweigerd(self) -> None:
        for form_class, veld in self.VELDEN:
            for invoer in ("12,34,56", "1.128.55", "abc", "-1", "1,128", "12,345"):
                with self.subTest(veld=veld, invoer=invoer):
                    form = form_class({veld: invoer}, tenant=self.tenant)
                    self.assertFalse(form.is_valid())
                    self.assertIn(veld, form.errors)

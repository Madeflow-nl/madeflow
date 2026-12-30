"""Tests voor `StaffPasswordForgotForm` (wachtwoord vergeten, medewerkers)."""

from __future__ import annotations

from accounts.forms import StaffPasswordForgotForm
from core.email_fields import IDN_EMAIL_MESSAGE
from core.test_base import MadeFlowTestCase


class StaffPasswordForgotFormTests(MadeFlowTestCase):
    def test_geldig_adres(self) -> None:
        form = StaffPasswordForgotForm({"email": "bakker@example.com"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["email"], "bakker@example.com")
        self.assertEqual(form.cleaned_data["turnstile_token"], "")

    def test_spaties_om_het_adres_vallen_weg(self) -> None:
        form = StaffPasswordForgotForm({"email": "  bakker@example.com "}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["email"], "bakker@example.com")

    def test_leeg_geweigerd(self) -> None:
        for data in ({}, {"email": ""}, {"email": "   "}):
            with self.subTest(data=data):
                form = StaffPasswordForgotForm(data, tenant=self.tenant)
                self.assertFalse(form.is_valid())
                self.assertIn("email", form.errors)

    def test_geen_emailvorm_geweigerd(self) -> None:
        for adres in ("geen-adres", "a@", "@example.com", "a b@example.com"):
            with self.subTest(adres=adres):
                form = StaffPasswordForgotForm({"email": adres}, tenant=self.tenant)
                self.assertFalse(form.is_valid())
                self.assertIn("email", form.errors)

    def test_vreemd_teken_in_het_domein_geweigerd(self) -> None:
        for adres in ("bakker@outlook.xn--com-uva", "bakker@exämple.com"):
            with self.subTest(adres=adres):
                form = StaffPasswordForgotForm({"email": adres}, tenant=self.tenant)
                self.assertFalse(form.is_valid())
                self.assertIn(IDN_EMAIL_MESSAGE, form.errors["email"])

    def test_te_lang_adres_geweigerd(self) -> None:
        form = StaffPasswordForgotForm({"email": f"{'a' * 250}@example.com"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("email", form.errors)

    def test_turnstile_token_wordt_doorgegeven(self) -> None:
        form = StaffPasswordForgotForm(
            {"email": "bakker@example.com", "turnstile_token": "tok-123"}, tenant=self.tenant
        )
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["turnstile_token"], "tok-123")

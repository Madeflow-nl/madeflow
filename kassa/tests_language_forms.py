"""Formuliermeldingen van de kassa in vier talen (BO02T100)."""

from __future__ import annotations

from django.utils.translation import override

from core.test_base import TwoTenantTestCase
from kassa.forms import PinUnlockForm, ReceiptEmailForm

TALEN = ("nl", "en", "de", "fr")


class KassaFormulierMeldingenTests(TwoTenantTestCase):
    def test_bon_per_mail_geeft_de_melding_in_de_taal_van_de_bezoeker(self) -> None:
        verwacht = (
            "Vul een geldig e-mailadres in.",
            "Enter a valid email address.",
            "Gib eine gültige E-Mail-Adresse ein.",
            "Saisissez une adresse e-mail valide.",
        )
        for taal, tekst in zip(TALEN, verwacht, strict=True):
            with override(taal), self.subTest(taal=taal):
                for data in ({}, {"email": "geen-adres"}):
                    form = ReceiptEmailForm(data, tenant=self.tenant)
                    self.assertFalse(form.is_valid())
                    self.assertEqual([str(f) for f in form.errors["email"]], [tekst])

    def test_pincode_van_zes_cijfers(self) -> None:
        verwacht = (
            "De pincode moet precies 6 cijfers zijn.",
            "The PIN must be exactly 6 digits.",
            "Die PIN muss genau 6 Ziffern haben.",
            "Le code PIN doit comporter exactement 6 chiffres.",
        )
        for taal, tekst in zip(TALEN, verwacht, strict=True):
            with override(taal), self.subTest(taal=taal):
                form = PinUnlockForm({"pin": "12"}, tenant=self.tenant)
                self.assertFalse(form.is_valid())
                self.assertEqual(str(form.errors["pin"][0]), tekst)

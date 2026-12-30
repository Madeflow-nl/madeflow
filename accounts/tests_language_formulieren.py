"""Foutmeldingen van voornaam-, tweestaps- en herstelcodeformulier in vier talen (BO01T010)."""

from __future__ import annotations

from django.contrib.auth.models import User
from django.test import SimpleTestCase
from django.utils import translation

from accounts.forms import TotpCodeForm, TotpRecoveryForm, VoornaamForm
from core.models import TenantStaff
from core.test_base import TwoTenantTestCase

CODE_CIJFERS = {
    "nl": "De code bestaat uit 6 cijfers.",
    "en": "The code consists of 6 digits.",
    "de": "Der Code besteht aus 6 Ziffern.",
    "fr": "Le code se compose de 6 chiffres.",
}
CODE_LEEG = {
    "nl": "Voer de 6-cijfercode in.",
    "en": "Enter the 6-digit code.",
    "de": "Gib den 6-stelligen Code ein.",
    "fr": "Saisissez le code à 6 chiffres.",
}
HERSTEL_LEEG = {
    "nl": "Voer een herstelcode in.",
    "en": "Enter a recovery code.",
    "de": "Gib einen Wiederherstellungscode ein.",
    "fr": "Saisissez un code de récupération.",
}
HERSTEL_VORM = {
    "nl": "Een herstelcode ziet eruit als",
    "en": "A recovery code looks like",
    "de": "Ein Wiederherstellungscode sieht so aus",
    "fr": "Un code de récupération ressemble à",
}
VOORNAAM_LEEG = {
    "nl": "Vul een voornaam in.",
    "en": "Enter a first name.",
    "de": "Gib einen Vornamen ein.",
    "fr": "Saisissez un prénom.",
}
VOORNAAM_BEZET = {
    "nl": "Die voornaam is al in gebruik in deze bakkerij. Kies een andere.",
    "en": "That first name is already in use in this bakery. Choose another one.",
    "de": "Dieser Vorname wird in dieser Bäckerei schon verwendet. Wähle einen anderen.",
    "fr": "Ce prénom est déjà utilisé dans cette boulangerie. Choisissez-en un autre.",
}


class CodeFormulierenTaalTests(SimpleTestCase):
    def _fouten(self, taal: str, form: TotpCodeForm | TotpRecoveryForm) -> str:
        with translation.override(taal):
            form.is_valid()
            return " ".join(str(m) for lijst in form.errors.values() for m in lijst)

    def test_totp_code(self) -> None:
        for taal in CODE_CIJFERS:
            with self.subTest(taal=taal):
                leeg = self._fouten(taal, TotpCodeForm({"code": ""}))
                self.assertIn(CODE_LEEG[taal], leeg)
                kort = self._fouten(taal, TotpCodeForm({"code": "123"}))
                self.assertIn(CODE_CIJFERS[taal], kort)
                letters = self._fouten(taal, TotpCodeForm({"code": "abcdef"}))
                self.assertIn(CODE_CIJFERS[taal], letters)
                if taal != "nl":
                    self.assertNotIn("cijfer", leeg + kort + letters)

    def test_herstelcode(self) -> None:
        for taal in HERSTEL_LEEG:
            with self.subTest(taal=taal):
                leeg = self._fouten(taal, TotpRecoveryForm({"code": ""}))
                self.assertIn(HERSTEL_LEEG[taal], leeg)
                vorm = self._fouten(taal, TotpRecoveryForm({"code": "abc"}))
                self.assertIn(HERSTEL_VORM[taal], vorm)
                if taal != "nl":
                    self.assertNotIn("herstelcode", leeg + vorm)


class VoornaamFormulierTaalTests(TwoTenantTestCase):
    def test_voornaam_fouten(self) -> None:
        bezet = User.objects.create_user(
            username="bezet", password="x", first_name="Piet"
        )  # noqa: S106
        TenantStaff.objects.create(user=bezet, tenant=self.tenant, role=TenantStaff.ROLE_BAKER)
        eigen = User.objects.create_user(
            username="eigen", password="x", first_name="Kees"
        )  # noqa: S106
        TenantStaff.objects.create(user=eigen, tenant=self.tenant, role=TenantStaff.ROLE_BAKER)
        for taal in VOORNAAM_LEEG:
            with self.subTest(taal=taal), translation.override(taal):
                leeg = VoornaamForm({"first_name": ""}, tenant=self.tenant, user=eigen)
                leeg.is_valid()
                self.assertIn(
                    VOORNAAM_LEEG[taal], " ".join(str(m) for m in leeg.errors["first_name"])
                )
                dubbel = VoornaamForm({"first_name": "Piet"}, tenant=self.tenant, user=eigen)
                dubbel.is_valid()
                self.assertIn(
                    VOORNAAM_BEZET[taal], " ".join(str(m) for m in dubbel.errors["first_name"])
                )

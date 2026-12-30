"""Tests voor BeveiligingForm (buitendeur 2FA-hoofdschakelaar + per-rol-plicht).

Borgt de nette-400 aan de voordeur: de master uitzetten zonder bevestiging is
ongeldig; aan laten of bewust uitzetten (met confirm) is geldig. De rol-toggles
worden als booleans geparsed. Conform CLAUDE.md (Form-test in dezelfde commit).
"""

from __future__ import annotations

from core.forms import BeveiligingForm
from core.test_base import MadeFlowTestCase


class BeveiligingFormTests(MadeFlowTestCase):
    def _form(self, data: dict[str, str]) -> BeveiligingForm:
        return BeveiligingForm(data, tenant=self.tenant)

    def test_master_off_without_confirm_invalid(self) -> None:
        form = self._form({})  # niets aangevinkt = master uit, geen confirm
        self.assertFalse(form.is_valid())

    def test_master_off_with_confirm_valid(self) -> None:
        form = self._form({"confirm_master_off": "on"})
        self.assertTrue(form.is_valid())
        self.assertFalse(form.cleaned_data["totp_active"])

    def test_master_on_valid_without_confirm(self) -> None:
        form = self._form({"totp_active": "on"})
        self.assertTrue(form.is_valid())
        self.assertTrue(form.cleaned_data["totp_active"])

    def test_role_toggles_parsed_as_booleans(self) -> None:
        form = self._form({"totp_active": "on", "baker_required": "on"})
        self.assertTrue(form.is_valid())
        self.assertTrue(form.cleaned_data["baker_required"])
        self.assertFalse(form.cleaned_data["employee_required"])

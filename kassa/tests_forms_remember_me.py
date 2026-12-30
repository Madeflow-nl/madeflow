"""Tests voor RememberMeAuthenticationForm (het onthoud-mij-veld).

PLAN_KASSA_PINCODE_LOGIN COMMIT_5. Het login + enroll-gedrag zelf wordt
end-to-end gedekt in tests_remember_me.py; hier alleen het toegevoegde veld.
"""

from __future__ import annotations

from core.test_base import MadeFlowTestCase
from kassa.forms import RememberMeAuthenticationForm


class RememberMeAuthenticationFormTests(MadeFlowTestCase):
    """De form voegt een niet-verplicht remember_me-veld toe."""

    def test_remember_me_field_present_and_optional(self) -> None:
        form = RememberMeAuthenticationForm()
        self.assertIn("remember_me", form.fields)
        self.assertFalse(form.fields["remember_me"].required)

    def test_username_password_fields_blijven(self) -> None:
        """De basis-velden van AuthenticationForm blijven intact."""
        form = RememberMeAuthenticationForm()
        self.assertIn("username", form.fields)
        self.assertIn("password", form.fields)

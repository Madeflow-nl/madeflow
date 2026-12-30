"""Alleen een vrijgegeven taal komt door de inputgrens."""

from __future__ import annotations

from core.forms_language import LanguagePreferenceForm, LanguageReturnForm
from core.test_base import TwoTenantTestCase


class LanguagePreferenceFormTests(TwoTenantTestCase):
    def test_choices_follow_tenant_release(self) -> None:
        self.tenant.language_pack = "nl_en_de_fr"
        for tenant, allowed in (
            (self.tenant, ("nl", "en", "de", "fr")),
            (self.other_tenant, ("nl",)),
        ):
            for language in ("nl", "en", "de", "fr", "es", "", "../fr"):
                form = LanguagePreferenceForm({"language": language}, tenant=tenant)
                self.assertEqual(form.is_valid(), language in allowed)

    def test_missing_tenant_does_not_offer_extra_languages_or_profile_ids(self) -> None:
        form = LanguagePreferenceForm(
            {"language": "fr", "staff_id": str(self.staff.pk)}, tenant=None
        )
        self.assertFalse(form.is_valid())
        self.assertEqual(set(form.fields), {"language", "next"})

    def test_return_target_is_limited_to_current_secure_host(self) -> None:
        for target, valid in (
            ("", True),
            ("/orders/?page=2#open", True),
            ("https://backoffice.example.nl/orders/", True),
            ("http://backoffice.example.nl/orders/", False),
            ("//evil.example/", False),
            ("https://evil.example/", False),
            ("javascript:alert(1)", False),
            ("///evil.example/", False),
            ("/" * 2049, False),
        ):
            with self.subTest(target=target):
                form = LanguagePreferenceForm(
                    {"language": "nl", "next": target},
                    tenant=self.tenant,
                    host="backoffice.example.nl",
                    require_https=True,
                )
                self.assertEqual(form.is_valid(), valid)
                if valid:
                    self.assertEqual(form.cleaned_data["next"], target or "/")

    def test_return_form_validates_get_without_language_or_profile_fields(self) -> None:
        form = LanguageReturnForm({"next": "/orders/", "language": "de"})
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data, {"next": "/orders/"})
        self.assertFalse(LanguageReturnForm({"next": "https://evil.example/"}).is_valid())

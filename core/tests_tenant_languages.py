"""Tenantvrijgave is atomair; intrekken bewaart historische taal en voorkeur."""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from core.language_policy import (
    SUPPORTED_LANGUAGES,
    allowed_languages,
    require_selectable_language,
    require_supported_language,
    resolve_interactive_language,
)
from core.models import Tenant
from core.test_base import TwoTenantTestCase


class TenantLanguageTests(TwoTenantTestCase):
    def test_existing_and_new_tenants_default_to_dutch(self) -> None:
        for tenant in (self.tenant, self.other_tenant):
            with self.subTest(tenant=tenant.pk):
                tenant.refresh_from_db()
                self.assertEqual(tenant.default_language, "nl")
                self.assertEqual(tenant.language_pack, "nl")
                self.assertEqual(allowed_languages(tenant), ("nl",))

    def test_release_enables_all_four_only_for_own_tenant(self) -> None:
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.default_language = "fr"
        self.tenant.save(update_fields=["language_pack", "default_language"])
        self.tenant.refresh_from_db()
        with self.assertNumQueries(0):
            self.assertEqual(allowed_languages(self.tenant), SUPPORTED_LANGUAGES)
            self.assertEqual(allowed_languages(self.other_tenant), ("nl",))
            self.assertEqual(resolve_interactive_language(self.tenant), "fr")
            self.assertEqual(resolve_interactive_language(self.tenant, "de", "en"), "de")
            self.assertEqual(require_selectable_language(self.tenant, "en"), "en")

    def test_withdrawal_preserves_french_default_and_historical_support(self) -> None:
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.default_language = "fr"
        self.tenant.save(update_fields=["language_pack", "default_language"])
        self.tenant.language_pack = "nl"
        self.tenant.save(update_fields=["language_pack"])
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.default_language, "fr")
        self.assertEqual(resolve_interactive_language(self.tenant, "fr"), "nl")
        self.assertEqual(require_supported_language("fr"), "fr")
        with self.assertRaisesRegex(ValueError, "language_not_released"):
            require_selectable_language(self.tenant, "fr")

    def test_partial_or_unknown_release_is_rejected_by_model_and_database(self) -> None:
        for value in ("en", "nl_en", "", "all"):
            with self.subTest(value=value):
                self.tenant.language_pack = value
                with self.assertRaises(ValidationError):
                    self.tenant.full_clean()
                with self.assertRaises(IntegrityError), transaction.atomic():
                    Tenant.objects.filter(pk=self.tenant.pk).update(language_pack=value)
                self.assertEqual(allowed_languages(self.tenant), ("nl",))

    def test_invalid_default_is_rejected_and_unsafe_read_falls_back(self) -> None:
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.default_language = "es"
        with self.assertRaises(ValidationError):
            self.tenant.full_clean()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Tenant.objects.filter(pk=self.tenant.pk).update(default_language="es")
        self.assertEqual(resolve_interactive_language(self.tenant), "nl")

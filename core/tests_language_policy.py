"""Keuzerecht en historische documenttaal zijn afzonderlijke grenzen."""

from __future__ import annotations

from django.conf import settings

from core.language_policy import (
    SUPPORTED_LANGUAGES,
    allowed_languages,
    normalize_language,
    require_selectable_language,
    require_supported_language,
    resolve_interactive_language,
)
from core.test_base import MadeFlowTestCase


class LanguagePolicyTests(MadeFlowTestCase):
    def test_four_catalog_languages_and_project_locale_path(self) -> None:
        self.assertEqual(tuple(code for code, _ in settings.LANGUAGES), SUPPORTED_LANGUAGES)
        self.assertEqual(settings.LOCALE_PATHS, [settings.BASE_DIR / "locale"])
        self.assertEqual(settings.TIME_ZONE, "Europe/Amsterdam")

    def test_dutch_legacy_code_normalizes_to_canonical_code(self) -> None:
        for value in ("nl", "nl-nl", "NL-NL", " nl_NL "):
            with self.subTest(value=value):
                self.assertEqual(normalize_language(value), "nl")
                self.assertEqual(require_supported_language(value), "nl")

    def test_unknown_values_cannot_be_written_as_document_language(self) -> None:
        values: tuple[object, ...] = (
            None,
            "",
            "es",
            "fr-fr",
            "de-DE",
            "en-US",
            True,
            1,
            [],
            "../fr",
        )
        for value in values:
            with self.subTest(value=value):
                self.assertIsNone(normalize_language(value))
                with self.assertRaisesRegex(ValueError, "unsupported_language"):
                    require_supported_language(value)

    def test_catalog_installation_does_not_release_interactive_choices(self) -> None:
        self.assertEqual(allowed_languages(self.tenant), ("nl",))
        self.assertEqual(require_selectable_language(self.tenant, "nl-nl"), "nl")
        for code in ("en", "de", "fr"):
            with self.subTest(code=code):
                with self.assertRaisesRegex(ValueError, "language_not_released"):
                    require_selectable_language(self.tenant, code)

    def test_historical_french_stays_supported_without_interactive_release(self) -> None:
        self.assertEqual(require_supported_language("fr"), "fr")
        self.assertNotIn("fr", allowed_languages(self.tenant))

    def test_invalid_or_unreleased_read_values_fall_back_without_queries(self) -> None:
        with self.assertNumQueries(0):
            self.assertEqual(resolve_interactive_language(self.tenant, "es", "fr"), "nl")
            self.assertEqual(resolve_interactive_language(self.tenant, None, "NL-NL"), "nl")
            self.assertEqual(resolve_interactive_language(None, "de"), "nl")
            self.assertEqual(allowed_languages(None), ("nl",))

    def test_invalid_interactive_write_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "unsupported_language"):
            require_selectable_language(self.tenant, "es")

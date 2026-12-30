"""Betaalproviderlocales afbakenen, zonder netwerk (COMMIT_79)."""

from __future__ import annotations

from django.test import SimpleTestCase

from payments.language import (
    ENDPOINT_ACCEPTS_LOCALE,
    MOLLIE_PAYMENT_LOCALES,
    ProviderLocaleError,
    mollie_locale,
    mollie_locale_fields,
)


class MollieLocaleTests(SimpleTestCase):
    def test_each_released_language_maps_to_a_documented_mollie_locale(self) -> None:
        self.assertEqual(
            {taal: mollie_locale(taal) for taal in ("nl", "en", "de", "fr")},
            {"nl": "nl_NL", "en": "en_GB", "de": "de_DE", "fr": "fr_FR"},
        )
        self.assertEqual(set(MOLLIE_PAYMENT_LOCALES), {"nl", "en", "de", "fr"})

    def test_unknown_language_fails_closed(self) -> None:
        for taal in ("", "es", "NL", "nl_NL", "en-GB"):
            with self.subTest(taal=taal), self.assertRaises(ProviderLocaleError):
                mollie_locale(taal)

    def test_payments_endpoint_gets_locale_and_nothing_else(self) -> None:
        self.assertEqual(mollie_locale_fields("payments", "fr"), {"locale": "fr_FR"})
        self.assertEqual(mollie_locale_fields("payments", "nl"), {"locale": "nl_NL"})

    def test_payment_links_never_get_a_locale_but_still_check_the_language(self) -> None:
        self.assertEqual(mollie_locale_fields("payment_links", "de"), {})
        self.assertFalse(ENDPOINT_ACCEPTS_LOCALE["payment_links"])
        with self.assertRaises(ProviderLocaleError):
            mollie_locale_fields("payment_links", "es")

    def test_unknown_endpoint_is_refused(self) -> None:
        for endpoint in ("terminal", "orders", ""):
            with self.subTest(endpoint=endpoint), self.assertRaises(ProviderLocaleError):
                mollie_locale_fields(endpoint, "nl")  # type: ignore[arg-type]

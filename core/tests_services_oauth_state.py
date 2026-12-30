"""Tests voor de gedeelde OAuth-state-nonce helper (core.services.oauth_state).

Dekt: nonce genereren -> consumeren geeft (tenant_id, provider); tweede consume
geeft None (single-use / replay-bescherming); leeg of onbekend nonce geeft None
(fail-closed, geen exception).
"""

from __future__ import annotations

from types import SimpleNamespace

from django.core.exceptions import PermissionDenied
from django.test import SimpleTestCase

from core.services.oauth_state import (
    claim_oauth_callback,
    consume_oauth_state,
    consume_oauth_state_full,
    consume_oauth_state_record,
    ensure_oauth_allowed,
    park_oauth_callback,
    store_oauth_state,
)


class OAuthStateHelperTests(SimpleTestCase):
    """Generate/consume/replay van het state-nonce."""

    def test_store_then_consume_returns_tenant_and_provider(self) -> None:
        state = store_oauth_state(42, "google")
        self.assertTrue(state)
        self.assertEqual(consume_oauth_state(state), (42, "google"))

    def test_second_consume_returns_none(self) -> None:
        state = store_oauth_state(7, "moneybird")
        self.assertEqual(consume_oauth_state(state), (7, "moneybird"))
        # Single-use: een tweede consume van hetzelfde nonce faalt (replay).
        self.assertIsNone(consume_oauth_state(state))

    def test_empty_state_returns_none(self) -> None:
        self.assertIsNone(consume_oauth_state(""))

    def test_unknown_state_returns_none(self) -> None:
        self.assertIsNone(consume_oauth_state("does-not-exist"))


class OAuthStateReturnToTests(SimpleTestCase):
    """De server-gekozen return_to-bestemming in het nonce."""

    def test_store_with_return_to_roundtrips_via_consume_full(self) -> None:
        state = store_oauth_state(5, "mollie", "onboarding")
        self.assertEqual(consume_oauth_state_full(state), (5, "mollie", "onboarding"))

    def test_default_return_to_is_settings(self) -> None:
        state = store_oauth_state(5, "mollie")
        self.assertEqual(consume_oauth_state_full(state), (5, "mollie", "settings"))

    def test_consume_two_tuple_still_works_with_return_to_stored(self) -> None:
        # Back-compat: de 2-tuple-variant negeert return_to (google/accounting ongemoeid).
        state = store_oauth_state(5, "mollie", "onboarding")
        self.assertEqual(consume_oauth_state(state), (5, "mollie"))

    def test_consume_full_is_single_use(self) -> None:
        state = store_oauth_state(5, "mollie", "onboarding")
        self.assertEqual(consume_oauth_state_full(state), (5, "mollie", "onboarding"))
        self.assertIsNone(consume_oauth_state_full(state))

    def test_consume_full_unknown_state_returns_none(self) -> None:
        self.assertIsNone(consume_oauth_state_full("nope"))


class OAuthParkClaimTests(SimpleTestCase):
    """B1 (BakteamROOD okt 2026): alleen de starter rondt de koppeling af."""

    def _parked(self, user_id: int | None = 11) -> str:
        record = consume_oauth_state_record(store_oauth_state(5, "mollie", user_id=user_id))
        assert record is not None
        key = park_oauth_callback(record, "CODE123")
        assert key is not None
        return key

    def test_record_bevat_starter(self) -> None:
        record = consume_oauth_state_record(store_oauth_state(5, "mollie", "onboarding", 11))
        assert record is not None
        self.assertEqual(
            (record.tenant_id, record.provider, record.return_to, record.user_id),
            (5, "mollie", "onboarding", 11),
        )

    def test_starter_claimt_code(self) -> None:
        parked = claim_oauth_callback(self._parked(), 5, 11, "mollie")
        assert parked is not None
        self.assertEqual((parked.code, parked.return_to), ("CODE123", "settings"))

    def test_state_zonder_starter_kan_niet_parkeren(self) -> None:
        record = consume_oauth_state_record(store_oauth_state(5, "mollie"))
        assert record is not None
        self.assertIsNone(park_oauth_callback(record, "CODE123"))

    def test_andere_gebruiker_geweigerd(self) -> None:
        self.assertIsNone(claim_oauth_callback(self._parked(), 5, 12, "mollie"))

    def test_andere_tenant_geweigerd(self) -> None:
        self.assertIsNone(claim_oauth_callback(self._parked(), 6, 11, "mollie"))

    def test_andere_provider_geweigerd(self) -> None:
        self.assertIsNone(claim_oauth_callback(self._parked(), 5, 11, "moneybird"))

    def test_tweede_claim_geweigerd(self) -> None:
        key = self._parked()
        self.assertIsNotNone(claim_oauth_callback(key, 5, 11, "mollie"))
        self.assertIsNone(claim_oauth_callback(key, 5, 11, "mollie"))

    def test_mislukte_claim_verbrandt_sleutel(self) -> None:
        key = self._parked()
        self.assertIsNone(claim_oauth_callback(key, 5, 12, "mollie"))
        # De echte starter kan daarna ook niet meer: wie de sleutel zag, mag niet raden.
        self.assertIsNone(claim_oauth_callback(key, 5, 11, "mollie"))

    def test_lege_of_onbekende_sleutel(self) -> None:
        self.assertIsNone(claim_oauth_callback("", 5, 11, "mollie"))
        self.assertIsNone(claim_oauth_callback("bestaat-niet", 5, 11, "mollie"))


class EnsureOAuthAllowedTests(SimpleTestCase):
    def test_demo_tenant_geweigerd(self) -> None:
        with self.assertRaises(PermissionDenied):
            ensure_oauth_allowed(SimpleNamespace(is_demo=True))  # type: ignore[arg-type]

    def test_echte_tenant_toegestaan(self) -> None:
        ensure_oauth_allowed(SimpleNamespace(is_demo=False))  # type: ignore[arg-type]

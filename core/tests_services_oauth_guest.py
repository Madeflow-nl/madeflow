"""State en claim voor een boekhouder zonder account (PLAN_BOEKHOUDWIZARD V6b)."""

from __future__ import annotations

from typing import Any
from unittest import mock

from django.core.cache import cache
from django.test import TestCase

from core.services import oauth_guest
from core.services.oauth_state import (
    OAuthStateRecord,
    claim_oauth_callback,
    consume_oauth_state_record,
    park_oauth_callback,
    store_oauth_state,
)

_OWN: dict[str, Any] = {
    "tenant_id": 1,
    "provider": "exact",
    "invite_id": 7,
    "browser_secret": "browser-a",
}


class GuestOAuthTests(TestCase):
    def setUp(self) -> None:
        cache.clear()

    def _record(self) -> OAuthStateRecord:
        state = oauth_guest.store_guest_state(**_OWN, return_to="boekhouder")
        record = consume_oauth_state_record(state)
        assert record is not None
        self.assertIsNone(consume_oauth_state_record(state))  # state werkt één keer
        return record

    def _parked(self) -> str:
        key = oauth_guest.park_guest_callback(self._record(), "code-1")
        assert key is not None
        return key

    def test_zelfde_browser_krijgt_de_code_een_keer(self) -> None:
        key = self._parked()
        parked = oauth_guest.claim_guest_callback(key, **_OWN)
        assert parked is not None
        self.assertEqual((parked.code, parked.return_to), ("code-1", "boekhouder"))
        self.assertIsNone(oauth_guest.claim_guest_callback(key, **_OWN))

    def test_alles_wat_afwijkt_weigert_en_verbrandt_de_sleutel(self) -> None:
        afwijkend: list[dict[str, Any]] = [
            {"browser_secret": "browser-b"},
            {"browser_secret": ""},
            {"invite_id": 8},
            {"tenant_id": 2},
            {"provider": "moneybird"},
        ]
        for anders in afwijkend:
            with self.subTest(anders=anders):
                key = self._parked()
                self.assertIsNone(oauth_guest.claim_guest_callback(key, **{**_OWN, **anders}))
                self.assertIsNone(oauth_guest.claim_guest_callback(key, **_OWN))

    def test_twee_gelijktijdige_claims_een_winnaar(self) -> None:
        """Beide lezen de code vóór de ander hem wist."""
        key = self._parked()
        with mock.patch.object(cache, "delete"):
            uitkomsten = [oauth_guest.claim_guest_callback(key, **_OWN) for _ in range(2)]
        self.assertEqual([u is not None for u in uitkomsten], [True, False])

    def test_gewone_claim_en_boekhouderclaim_pakken_elkaars_code_niet(self) -> None:
        self.assertIsNone(park_oauth_callback(self._record(), "code-1"))
        self.assertIsNone(claim_oauth_callback(self._parked(), 1, 5, "exact"))
        van_gebruiker = consume_oauth_state_record(store_oauth_state(1, "exact", user_id=5))
        assert van_gebruiker is not None
        self.assertIsNone(oauth_guest.park_guest_callback(van_gebruiker, "code-2"))
        key = park_oauth_callback(van_gebruiker, "code-2")
        assert key is not None
        self.assertIsNone(oauth_guest.claim_guest_callback(key, **_OWN))

    def test_browserwaarde_staat_nergens_leesbaar(self) -> None:
        with mock.patch.object(cache, "set") as bewaard:
            oauth_guest.store_guest_state(**_OWN, return_to="boekhouder")
        self.assertNotIn("browser-a", str(bewaard.call_args))
        self.assertIn(oauth_guest.hash_browser_secret("browser-a"), str(bewaard.call_args))

    def test_zonder_browserwaarde_geen_state(self) -> None:
        with self.assertRaises(ValueError):
            oauth_guest.store_guest_state(**{**_OWN, "browser_secret": ""}, return_to="x")

    def test_browserwaarde_is_elke_keer_anders(self) -> None:
        self.assertNotEqual(oauth_guest.new_browser_secret(), oauth_guest.new_browser_secret())

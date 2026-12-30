"""Tests voor de gedeelde credential-encryptie-helper.

`core/services/encrypted_credentials.py` - Fernet value-level encryptie van
secrets binnen een JSON-dict. Gedeelde core-variant van de orders-helper. Zie
docs/features/mollie-connect.md.
"""

from __future__ import annotations

from typing import Any

from cryptography.fernet import Fernet

from core.services.encrypted_credentials import get_secret, set_secret
from core.test_base import MadeFlowTestCase


class EncryptedCredentialsHelperTests(MadeFlowTestCase):
    """Pure-function tests voor set_secret/get_secret."""

    def test_set_then_get_returns_original(self) -> None:
        creds: dict[str, Any] = {}
        set_secret(creds, "access_token", "tok_geheim_123")
        self.assertEqual(get_secret(creds, "access_token"), "tok_geheim_123")

    def test_stored_value_has_enc_prefix_and_is_ciphertext(self) -> None:
        creds: dict[str, Any] = {}
        set_secret(creds, "access_token", "tok_geheim_123")
        stored = creds["access_token"]
        self.assertTrue(stored.startswith("enc::"))
        # De platte token mag GEEN substring van de opslag zijn (echt ciphertext).
        self.assertNotIn("tok_geheim_123", stored)

    def test_empty_value_stays_empty_and_unencrypted(self) -> None:
        creds: dict[str, Any] = {}
        set_secret(creds, "access_token", "")
        self.assertEqual(creds["access_token"], "")
        self.assertFalse(creds["access_token"].startswith("enc::"))

    def test_legacy_plaintext_returned_as_is(self) -> None:
        # Oude data zonder enc::-prefix: deterministisch als platte tekst terug.
        creds: dict[str, Any] = {"access_token": "platte_oude_token"}
        self.assertEqual(get_secret(creds, "access_token"), "platte_oude_token")

    def test_empty_and_missing_key_return_empty(self) -> None:
        self.assertEqual(get_secret({}, "access_token"), "")
        self.assertEqual(get_secret({"access_token": ""}, "access_token"), "")

    def test_wrong_key_fails_closed_and_logs(self) -> None:
        # Waarde versleuteld onder een ANDERE Fernet-key dan FIELD_ENCRYPTION_KEY:
        # nette terugval (lege string), geen crash en geen plaintext-lek.
        other = Fernet(Fernet.generate_key())
        token = other.encrypt(b"tok_geheim_123").decode()
        creds: dict[str, Any] = {"access_token": f"enc::{token}"}

        with self.assertLogs(level="ERROR") as cm:
            result = get_secret(creds, "access_token")

        self.assertEqual(result, "")  # fail-closed, geen ciphertext-als-token
        self.assertTrue(cm.records)  # key-mismatch is luidruchtig (ERROR gelogd)

    def test_distinct_keys_distinct_ciphertext(self) -> None:
        # Twee verschillende dicts/secrets: geen gedeelde of verwisselde opslag.
        creds_a: dict[str, Any] = {}
        creds_b: dict[str, Any] = {}
        set_secret(creds_a, "access_token", "token_A")
        set_secret(creds_b, "access_token", "token_B")
        self.assertNotEqual(creds_a["access_token"], creds_b["access_token"])
        self.assertEqual(get_secret(creds_a, "access_token"), "token_A")
        self.assertEqual(get_secret(creds_b, "access_token"), "token_B")

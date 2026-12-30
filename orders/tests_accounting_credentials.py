"""Tests voor de credential-encryptie-helper.

`orders/services/accounting_credentials.py` - Fernet value-level encryptie van
secrets binnen AccountingConfig.credentials. Zie
docs/features/accounting-credentials-encryptie.md.
"""

from __future__ import annotations

from typing import Any
from unittest import skipIf

from cryptography.fernet import Fernet

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.services.accounting_credentials import get_secret, set_secret

# SnelStart-flow is WIP; deze test wacht op het SnelStart B2B-partnerantwoord.
# Tracker 370810d2-3115-8177. Zet _SNELSTART_WIP op False en werk de test bij
# zodra de SnelStart bearer-flow af is.
_SNELSTART_WIP = True
_SNELSTART_WIP_REASON = "Boekhouding-tab/SnelStart-flow WIP, wacht op SnelStart (tracker 370810d2)"


class AccountingCredentialsHelperTests(MadeFlowTestCase):
    """Pure-function tests voor set_secret/get_secret."""

    def test_set_then_get_roundtrip(self) -> None:
        creds: dict[str, Any] = {}
        set_secret(creds, "access_token", "tok_geheim_123")
        self.assertEqual(get_secret(creds, "access_token"), "tok_geheim_123")

    def test_stored_value_is_ciphertext_not_substring(self) -> None:
        creds: dict[str, Any] = {}
        set_secret(creds, "access_token", "tok_geheim_123")
        stored = creds["access_token"]
        # De platte token mag GEEN substring van de opslag zijn (echt ciphertext).
        self.assertNotIn("tok_geheim_123", stored)
        self.assertTrue(stored.startswith("enc::"))

    def test_legacy_plaintext_returned_as_is(self) -> None:
        # Oude data zonder enc::-prefix: deterministisch als platte tekst terug.
        creds: dict[str, Any] = {"access_token": "platte_oude_token"}
        self.assertEqual(get_secret(creds, "access_token"), "platte_oude_token")

    def test_wrong_key_fails_closed_and_logs(self) -> None:
        # Waarde versleuteld onder een ANDERE Fernet-key dan FIELD_ENCRYPTION_KEY.
        other = Fernet(Fernet.generate_key())
        token = other.encrypt(b"tok_geheim_123").decode()
        creds: dict[str, Any] = {"access_token": f"enc::{token}"}

        with self.assertLogs(level="ERROR") as cm:
            result = get_secret(creds, "access_token")

        self.assertEqual(result, "")  # fail-closed, geen ciphertext-als-token
        self.assertTrue(cm.records)  # key-mismatch is luidruchtig (ERROR gelogd)

    def test_empty_and_missing_key(self) -> None:
        self.assertEqual(get_secret({}, "access_token"), "")
        self.assertEqual(get_secret({"access_token": ""}, "access_token"), "")
        creds: dict[str, Any] = {}
        set_secret(creds, "access_token", "")
        self.assertEqual(creds["access_token"], "")

    def test_no_raw_secret_access_outside_helper(self) -> None:
        """Regressie-guard: secret-keys mogen alleen via de helper, niet raw uit
        creds/credentials. Voorkomt dat de encryptie stilletjes terugregresseert."""
        import re
        from pathlib import Path

        secret_keys = [
            "access_token",
            "refresh_token",
            "bearer_token",
            "primary_key",
            "client_key",
        ]
        pattern = re.compile(
            r"(creds|credentials)(\.get\(|\[)\s*[\"'](" + "|".join(secret_keys) + r")[\"']"
        )
        orders_dir = Path(__file__).resolve().parent
        offenders: list[str] = []
        for py in orders_dir.rglob("*.py"):
            if py.name == "accounting_credentials.py" or "test" in py.name:
                continue
            for lineno, line in enumerate(py.read_text(encoding="utf-8").splitlines(), 1):
                if pattern.search(line):
                    offenders.append(f"{py.relative_to(orders_dir)}:{lineno}")
        self.assertEqual(offenders, [], f"Raw secret-access buiten helper: {offenders}")


class AccountingCredentialsIntegrationTests(TwoTenantTestCase):
    """Encryptie toegepast op de echte sites + tenant-isolatie."""

    def test_store_tokens_encrypts_get_valid_token_decrypts(self) -> None:
        from orders.models import AccountingConfig
        from orders.services.accounting_oauth import get_valid_token, store_tokens

        config = AccountingConfig.objects.create(tenant=self.tenant, provider="moneybird")
        store_tokens(config, "acc_plain", "ref_plain", 3600)
        config.refresh_from_db()

        # Opgeslagen waarden zijn ciphertext, niet de platte tokens.
        self.assertNotIn("acc_plain", config.credentials["access_token"])
        self.assertNotIn("ref_plain", config.credentials["refresh_token"])
        self.assertTrue(config.credentials["access_token"].startswith("enc::"))
        # expires_at blijft plat (niet-secret).
        self.assertIsInstance(config.credentials["expires_at"], int)
        # Lezen ontsleutelt.
        self.assertEqual(get_valid_token(config), "acc_plain")

    @skipIf(_SNELSTART_WIP, _SNELSTART_WIP_REASON)
    def test_snelstart_headers_decrypt_secrets(self) -> None:
        from orders.models import AccountingConfig
        from orders.services.providers.snelstart import _get_headers

        creds: dict[str, Any] = {}
        set_secret(creds, "primary_key", "PRIM_plain")
        set_secret(creds, "bearer_token", "BEAR_plain")
        config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="snelstart", credentials=creds
        )

        headers = _get_headers(config)
        self.assertEqual(headers["Ocp-Apim-Subscription-Key"], "PRIM_plain")
        self.assertEqual(headers["Authorization"], "Bearer BEAR_plain")

    def test_tenant_isolation_each_config_own_tokens(self) -> None:
        from orders.models import AccountingConfig
        from orders.services.accounting_oauth import get_valid_token, store_tokens

        cfg_a = AccountingConfig.objects.create(tenant=self.tenant, provider="moneybird")
        cfg_b = AccountingConfig.objects.create(tenant=self.other_tenant, provider="moneybird")
        store_tokens(cfg_a, "token_A", "ref_A", 3600)
        store_tokens(cfg_b, "token_B", "ref_B", 3600)
        cfg_a.refresh_from_db()
        cfg_b.refresh_from_db()

        self.assertEqual(get_valid_token(cfg_a), "token_A")
        self.assertEqual(get_valid_token(cfg_b), "token_B")
        # Verschillende ciphertext per tenant: geen gedeelde/verwisselde opslag.
        self.assertNotEqual(cfg_a.credentials["access_token"], cfg_b.credentials["access_token"])

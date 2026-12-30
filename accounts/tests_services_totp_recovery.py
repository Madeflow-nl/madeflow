"""Tests voor accounts/services/totp_recovery.py (herstelcodes).

Borgt: gehasht opgeslagen, eenmalig, fail-closed. Conform CLAUDE.md (service-laag
krijgt een test in dezelfde commit).
"""

from __future__ import annotations

from accounts.models import TotpRecoveryCode
from accounts.services.totp_recovery import consume_code, generate_codes
from core.test_base import MadeFlowTestCase


class TotpRecoveryServiceTests(MadeFlowTestCase):
    def test_generate_returns_ten_codes(self) -> None:
        codes = generate_codes(self.user)
        self.assertEqual(len(codes), 10)
        self.assertEqual(TotpRecoveryCode.objects.filter(user=self.user).count(), 10)

    def test_codes_have_64_bit_entropy(self) -> None:
        """Vorm xxxxxxxx-xxxxxxxx = 16 hex = 64 bit (niet brute-forcebaar)."""
        for code in generate_codes(self.user):
            hex_part = code.replace("-", "")
            self.assertEqual(len(hex_part), 16)
            int(hex_part, 16)  # geldige hex, anders ValueError

    def test_codes_stored_hashed_not_plaintext(self) -> None:
        codes = generate_codes(self.user)
        stored = list(
            TotpRecoveryCode.objects.filter(user=self.user).values_list("code_hash", flat=True)
        )
        for code in codes:
            self.assertNotIn(code, stored)  # plaintext mag nergens in de DB staan

    def test_consume_valid_code_once(self) -> None:
        codes = generate_codes(self.user)
        self.assertTrue(consume_code(self.user, codes[0]))
        # tweede keer dezelfde code -> geweigerd (eenmalig)
        self.assertFalse(consume_code(self.user, codes[0]))
        used = TotpRecoveryCode.objects.filter(user=self.user, used_at__isnull=False).count()
        self.assertEqual(used, 1)

    def test_consume_wrong_code_fails_closed(self) -> None:
        generate_codes(self.user)
        self.assertFalse(consume_code(self.user, "ffff-ffff"))

    def test_consume_empty_fails_closed(self) -> None:
        generate_codes(self.user)
        self.assertFalse(consume_code(self.user, ""))

    def test_regenerate_replaces_old_set(self) -> None:
        old = generate_codes(self.user)
        generate_codes(self.user)  # verse set
        self.assertFalse(consume_code(self.user, old[0]))  # oude code werkt niet meer
        self.assertEqual(TotpRecoveryCode.objects.filter(user=self.user).count(), 10)

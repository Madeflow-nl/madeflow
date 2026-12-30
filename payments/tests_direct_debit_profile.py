"""Profielcheck voor automatische incasso (PLAN_HERHALING_INCASSO COMMIT_3).

Kan het Mollie-profiel van deze bakkerij een machtiging aanmaken? Alleen een
profiel met iDEAL (de eerste betaling) en SEPA-incasso (de afschrijving) is
klaar; al het andere is fail-closed niet klaar.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from django.core.cache import cache

from core.test_base import MadeFlowTestCase
from payments.services_direct_debit import verify_direct_debit_ready

_CLIENT = "payments.services_direct_debit.MollieClient"
_TEST_KEY = "test_aBcD1234567890aBcD1234567890xy"


def _mollie_methods(*codes: str) -> list[MagicMock]:
    """Een Mollie-methodenlijst met precies deze codes."""
    return [MagicMock(id=code) for code in codes]


class VerifyDirectDebitReadyTests(MadeFlowTestCase):
    """Alleen een profiel met iDEAL én SEPA-incasso is klaar; al het andere niet."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.tenant.mollie_api_key = _TEST_KEY
        self.tenant.save(update_fields=["mollie_api_key"])

    def test_ideal_bij_first_en_incasso_bij_recurring_is_klaar(self) -> None:
        """Zo zet Mollie het echt neer: elke methode in zijn eigen lijst.

        Alleen in de first-lijst kijken zou SEPA-incasso nooit vinden, en dan
        bleef de poort dicht terwijl het profiel in orde is (gevonden op de
        feature-server, 31 aug 2026).
        """
        with patch(_CLIENT) as mock_client:
            client = MagicMock()
            client.methods.list.side_effect = [
                _mollie_methods("creditcard", "ideal"),
                _mollie_methods("creditcard", "directdebit"),
            ]
            mock_client.return_value = client
            self.assertTrue(verify_direct_debit_ready(self.tenant))

    def test_beide_in_dezelfde_lijst_is_ook_klaar(self) -> None:
        """Zet Mollie ze ooit samen in één lijst, dan mag dat ook."""
        with patch(_CLIENT) as mock_client:
            client = MagicMock()
            client.methods.list.return_value = _mollie_methods("ideal", "directdebit")
            mock_client.return_value = client
            self.assertTrue(verify_direct_debit_ready(self.tenant))

    def test_ideal_alleen_voor_gewone_betalingen_is_niet_klaar(self) -> None:
        """De stand op de feature-server vóór SEPA-incasso was aangevraagd."""
        with patch(_CLIENT) as mock_client:
            client = MagicMock()
            client.methods.list.side_effect = [
                _mollie_methods("creditcard"),
                _mollie_methods("creditcard"),
            ]
            mock_client.return_value = client
            self.assertFalse(verify_direct_debit_ready(self.tenant))

    def test_incasso_ontbreekt_is_niet_klaar(self) -> None:
        with patch(_CLIENT) as mock_client:
            client = MagicMock()
            client.methods.list.return_value = _mollie_methods("ideal", "creditcard")
            mock_client.return_value = client
            self.assertFalse(verify_direct_debit_ready(self.tenant))

    def test_mollie_fout_is_niet_klaar(self) -> None:
        """Fail-closed: geen antwoord van Mollie betekent niet doorlaten."""
        with patch(_CLIENT) as mock_client:
            client = MagicMock()
            client.methods.list.side_effect = OSError("connection refused")
            mock_client.return_value = client
            self.assertFalse(verify_direct_debit_ready(self.tenant))

    def test_zonder_key_raakt_mollie_niet(self) -> None:
        self.tenant.mollie_api_key = ""
        self.tenant.save(update_fields=["mollie_api_key"])
        with patch(_CLIENT) as mock_client:
            self.assertFalse(verify_direct_debit_ready(self.tenant))
        mock_client.assert_not_called()

    def test_tweede_vraag_binnen_het_uur_raakt_mollie_niet(self) -> None:
        with patch(_CLIENT) as mock_client:
            client = MagicMock()
            client.methods.list.return_value = _mollie_methods("ideal", "directdebit")
            mock_client.return_value = client
            self.assertTrue(verify_direct_debit_ready(self.tenant))
            aantal = client.methods.list.call_count
            self.assertTrue(verify_direct_debit_ready(self.tenant))
            self.assertEqual(client.methods.list.call_count, aantal)

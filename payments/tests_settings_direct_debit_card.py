"""De instellingen-card Automatische incasso (PLAN_HERHALING_INCASSO COMMIT_18).

Alleen tonen, niets in te stellen: de poort zet MadeFlow aan bij afname en of het
Mollie-profiel het kan bepaalt Mollie. De card mag nooit "beschikbaar" zeggen
terwijl de knop straks weigert, dus hij gebruikt dezelfde check.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from django.core.cache import cache

from core.test_base import MadeFlowTestCase
from payments.views_settings import _direct_debit_state

_CLIENT = "payments.services_direct_debit.MollieClient"
_TEST_KEY = "test_aBcD1234567890aBcD1234567890xy"


class DirectDebitCardStateTests(MadeFlowTestCase):
    """Drie standen: uit, profiel niet klaar, beschikbaar."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()

    def test_poort_uit_is_uit(self) -> None:
        with patch(_CLIENT) as mock_client:
            self.assertEqual(_direct_debit_state(self.tenant), "off")
        mock_client.assert_not_called()

    def test_zonder_mollie_key_is_het_profiel_niet_klaar(self) -> None:
        self.tenant.direct_debit_enabled = True
        self.tenant.save(update_fields=["direct_debit_enabled"])
        with patch(_CLIENT) as mock_client:
            self.assertEqual(_direct_debit_state(self.tenant), "profile")
        mock_client.assert_not_called()

    def test_profiel_zonder_incasso_is_niet_klaar(self) -> None:
        self.tenant.direct_debit_enabled = True
        self.tenant.mollie_api_key = _TEST_KEY
        self.tenant.save(update_fields=["direct_debit_enabled", "mollie_api_key"])
        with patch(_CLIENT) as mock_client:
            client = MagicMock()
            client.methods.list.return_value = [MagicMock(id="ideal")]
            mock_client.return_value = client
            self.assertEqual(_direct_debit_state(self.tenant), "profile")

    def test_alles_open_is_beschikbaar(self) -> None:
        self.tenant.direct_debit_enabled = True
        self.tenant.mollie_api_key = _TEST_KEY
        self.tenant.save(update_fields=["direct_debit_enabled", "mollie_api_key"])
        with patch(_CLIENT) as mock_client:
            client = MagicMock()
            client.methods.list.return_value = [
                MagicMock(id="ideal"),
                MagicMock(id="directdebit"),
            ]
            mock_client.return_value = client
            self.assertEqual(_direct_debit_state(self.tenant), "ready")

    def test_card_staat_op_de_betalingen_tab(self) -> None:
        response = self.client.get(
            "/settings/betalingen/", HTTP_HOST=self.tenant.domain or "testserver"
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("Automatische incasso", response.content.decode())

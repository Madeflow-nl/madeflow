"""Tests voor de Mollie-key-isolatie in ``PaymentService.__init__`` (COMMIT_1).

Waarheids-contract (fail-closed): zodra een tenant is meegegeven is
``tenant.mollie_api_key`` verplicht — nooit terugvallen op de globale
``settings.MOLLIE_API_KEY`` (dat zou geld/acties op het verkeerde Mollie-account
zetten). Alleen ``tenant is None`` (platform/landing) mag de globale key.

Zie docs/plans/PLAN_MOLLIE_PINTERMINAL.md (COMMIT_1) +
security/mollie-client-globale-key-fallback-tenant-isolatie (vault).
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from django.core.exceptions import ImproperlyConfigured
from django.test import override_settings

from core.test_base import MadeFlowTestCase
from payments.services import PaymentService


class PaymentServiceKeyIsolationTests(MadeFlowTestCase):
    """De globale key mag nooit voor een tenant; tenant=None mag 'm wel."""

    @override_settings(MOLLIE_API_KEY="globale_key_mag_niet_lekken")
    @patch("payments.services.MollieClient")
    def test_tenant_met_eigen_key_gebruikt_die_key(self, mock_client_class: MagicMock) -> None:
        """Tenant met eigen key → die key, zelfs als er een globale key staat."""
        self.tenant.mollie_api_key = "eigen_tenant_key_123"
        self.tenant.save(update_fields=["mollie_api_key"])

        PaymentService(tenant=self.tenant)

        mock_client_class.return_value.set_api_key.assert_called_once_with("eigen_tenant_key_123")

    @override_settings(MOLLIE_API_KEY="globale_key_mag_niet_lekken")
    @patch("payments.services.MollieClient")
    def test_tenant_zonder_key_faalt_closed_geen_globale_fallback(
        self, mock_client_class: MagicMock
    ) -> None:
        """Tenant zonder eigen key → ImproperlyConfigured; valt NIET terug op de globale key."""
        self.tenant.mollie_api_key = ""
        self.tenant.save(update_fields=["mollie_api_key"])

        with self.assertRaises(ImproperlyConfigured):
            PaymentService(tenant=self.tenant)

        # Geen client opgezet met de globale key (geen lek).
        mock_client_class.return_value.set_api_key.assert_not_called()

    @override_settings(MOLLIE_API_KEY="globale_platform_key")
    @patch("payments.services.MollieClient")
    def test_tenant_none_gebruikt_globale_key(self, mock_client_class: MagicMock) -> None:
        """tenant=None (platform/landing) → de globale settings-key."""
        PaymentService(tenant=None)

        mock_client_class.return_value.set_api_key.assert_called_once_with("globale_platform_key")

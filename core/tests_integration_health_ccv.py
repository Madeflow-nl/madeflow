"""De koppelingscontrole en de Mollie-kaart bij een CCV-terminal (CCV_6b)."""

from __future__ import annotations

from typing import Any

from django.urls import reverse

from core.services.integration_health import CouplingStatus, build_integration_health
from core.test_base import TwoTenantTestCase
from orders.models.location import PickupLocation
from payments.models import MollieTerminal, TenantPaymentSettings


class _MetTerminals(TwoTenantTestCase):
    def terminal(self, tenant: Any, provider: str, last_status: str = "") -> MollieTerminal:
        location = PickupLocation.objects.create(tenant=tenant, name=f"Winkel {provider}")
        return MollieTerminal.objects.create(
            tenant=tenant,
            location=location,
            mollie_terminal_id=f"term_{tenant.pk}_{provider}",
            provider=provider,
            label=f"Terminal {provider}",
            last_status=last_status,
        )

    def geef_ccv_sleutel(self, tenant: Any) -> None:
        TenantPaymentSettings.objects.filter(tenant=tenant).update(ccv_api_key="t_nepsleutel")

    def pinterminal(self, tenant: Any) -> CouplingStatus:
        (status,) = (
            s
            for s in build_integration_health()
            if s.tenant_id == tenant.pk and s.key == "pinterminal"
        )
        return status


class KoppelingscontroleCcvTests(_MetTerminals):
    def test_ccv_terminal_met_sleutel_is_niet_gemeten_en_niet_stuk(self) -> None:
        """CCV kent geen status per terminal: nooit groen zonder bewijs, maar ook niet rood."""
        self.terminal(self.tenant, "ccv")
        self.geef_ccv_sleutel(self.tenant)

        status = self.pinterminal(self.tenant)

        self.assertEqual(status.status, "niet-gemeten")
        self.assertIn("CCV", status.reason)

    def test_ccv_terminal_zonder_sleutel_is_stuk_met_een_duidelijke_reden(self) -> None:
        self.terminal(self.tenant, "ccv")

        status = self.pinterminal(self.tenant)

        self.assertEqual(status.status, "stuk")
        self.assertIn("zonder CCV-sleutel", status.reason)

    def test_bakkerij_met_alleen_mollie_is_ongewijzigd(self) -> None:
        self.terminal(self.tenant, "mollie", "active")
        self.terminal(self.other_tenant, "mollie", "offline")

        self.assertEqual(self.pinterminal(self.tenant).status, "gezond")
        self.assertEqual(self.pinterminal(self.other_tenant).status, "stuk")

    def test_mollie_en_ccv_samen_volgen_de_gemeten_mollie_terminal(self) -> None:
        self.terminal(self.tenant, "mollie", "active")
        self.terminal(self.tenant, "ccv")
        self.geef_ccv_sleutel(self.tenant)

        self.assertEqual(self.pinterminal(self.tenant).status, "gezond")

    def test_ccv_terminal_van_de_ene_bakkerij_raakt_de_andere_niet(self) -> None:
        self.terminal(self.tenant, "ccv")
        self.geef_ccv_sleutel(self.other_tenant)

        self.assertEqual(self.pinterminal(self.tenant).status, "stuk")
        self.assertEqual(self.pinterminal(self.other_tenant).status, "niet-gekoppeld")

    def test_ccv_terminals_kosten_geen_extra_query(self) -> None:
        from core.services.integration_health import _pinterminal_statuses

        self.terminal(self.tenant, "ccv")
        self.terminal(self.other_tenant, "mollie", "active")

        with self.assertNumQueries(2):
            _pinterminal_statuses("pinterminal", "Pinterminal")


class MollieKaartTests(_MetTerminals):
    def test_mollie_kaart_toont_alleen_mollie_terminals(self) -> None:
        self.tenant.mollie_api_key = "live_eigenkey"
        self.tenant.save(update_fields=["mollie_api_key"])
        self.terminal(self.tenant, "mollie", "active")
        self.terminal(self.tenant, "ccv")

        response = self.client.get(reverse("core:settings_tab", kwargs={"tab": "betalingen"}))

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn("Terminal mollie", html)
        self.assertNotIn("Terminal ccv", html)

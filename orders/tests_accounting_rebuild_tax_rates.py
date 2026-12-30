"""Tests voor het rebuild_moneybird_tax_rates management command.

Het command herbouwt de opgeslagen `tax_rates`-mapping sales-only voor
reeds-gekoppelde Moneybird-tenants. Idempotent en fail-closed.
"""

from __future__ import annotations

from io import StringIO
from typing import Any, cast
from unittest.mock import MagicMock, patch

from django.core.management import call_command

from core.models import Tenant
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import AccountingConfig

# tax_rates.json met sales EN purchase op 9% en 21%: de build moet sales-only zijn.
TAX_RATES_JSON: list[dict[str, Any]] = [
    {"id": "1001", "percentage": "9.0", "tax_rate_type": "sales_invoice"},
    {"id": "2001", "percentage": "9.0", "tax_rate_type": "purchase_invoice"},
    {"id": "1002", "percentage": "21.0", "tax_rate_type": "sales_invoice"},
    {"id": "2002", "percentage": "21.0", "tax_rate_type": "purchase_invoice"},
]
EXPECTED_SALES_MAP = {"9.0": "1001", "21.0": "1002"}
OLD_BAD_MAP = {"9.0": "2001", "21.0": "2002"}  # purchase-ids

_PATCH_TARGET = "orders.management.commands.rebuild_moneybird_tax_rates._request_with_retry"


def _mock_tax_response(status_code: int = 200, payload: Any = None) -> MagicMock:
    return MagicMock(status_code=status_code, json=lambda: payload)


def _make_moneybird_config(
    tenant: Tenant, tax_rates: dict[str, str], *, is_active: bool = True
) -> AccountingConfig:
    tenant.accounting_enabled = True
    tenant.save(update_fields=["accounting_enabled"])
    return AccountingConfig.objects.create(
        tenant=tenant,
        provider="moneybird",
        is_active=is_active,
        credentials={
            "access_token": "test-token",
            "refresh_token": "test-refresh",
            "expires_at": 9999999999,
            "administration_id": "123456",
            "tax_rates": dict(tax_rates),
        },
    )


def _run_command(**kwargs: Any) -> str:
    out = StringIO()
    call_command("rebuild_moneybird_tax_rates", stdout=out, **kwargs)
    return out.getvalue()


class RebuildBehaviorTests(MadeFlowTestCase):
    """Kern-gedrag: rebuild, idempotentie, dry-run, fail-closed."""

    def setUp(self) -> None:
        super().setUp()
        self.config = _make_moneybird_config(self.tenant, OLD_BAD_MAP)

    def _reload_map(self) -> dict[str, str]:
        self.config.refresh_from_db()
        return cast("dict[str, str]", self.config.credentials["tax_rates"])

    @patch(_PATCH_TARGET)
    def test_rebuilds_to_sales_only(self, mock_req: MagicMock) -> None:
        mock_req.return_value = _mock_tax_response(payload=TAX_RATES_JSON)
        _run_command()
        self.assertEqual(self._reload_map(), EXPECTED_SALES_MAP)

    @patch(_PATCH_TARGET)
    def test_idempotent_second_run_no_change(self, mock_req: MagicMock) -> None:
        mock_req.return_value = _mock_tax_response(payload=TAX_RATES_JSON)
        _run_command()
        out = _run_command()
        self.assertEqual(self._reload_map(), EXPECTED_SALES_MAP)
        self.assertIn("ongewijzigd", out)

    @patch(_PATCH_TARGET)
    def test_dry_run_writes_nothing(self, mock_req: MagicMock) -> None:
        mock_req.return_value = _mock_tax_response(payload=TAX_RATES_JSON)
        out = _run_command(dry_run=True)
        self.assertEqual(self._reload_map(), OLD_BAD_MAP)
        self.assertIn("zou wijzigen", out)

    @patch(_PATCH_TARGET)
    def test_api_error_leaves_mapping_unchanged(self, mock_req: MagicMock) -> None:
        mock_req.return_value = _mock_tax_response(status_code=500, payload=None)
        out = _run_command()
        self.assertEqual(self._reload_map(), OLD_BAD_MAP)
        self.assertIn("overgeslagen", out)

    @patch(_PATCH_TARGET)
    def test_empty_sales_map_leaves_mapping_unchanged(self, mock_req: MagicMock) -> None:
        # Alleen purchase-tarieven -> lege sales-map -> fail-closed, geen overschrijving.
        purchase_only = [{"id": "2001", "percentage": "9.0", "tax_rate_type": "purchase_invoice"}]
        mock_req.return_value = _mock_tax_response(payload=purchase_only)
        out = _run_command()
        self.assertEqual(self._reload_map(), OLD_BAD_MAP)
        self.assertIn("overgeslagen", out)


class RebuildScopingTests(TwoTenantTestCase):
    """Tenant-scoping en provider/active-filtering."""

    @patch(_PATCH_TARGET)
    def test_tenant_scoping_limits_to_one(self, mock_req: MagicMock) -> None:
        config = _make_moneybird_config(self.tenant, OLD_BAD_MAP)
        other = _make_moneybird_config(self.other_tenant, {"9.0": "old"})
        mock_req.return_value = _mock_tax_response(payload=TAX_RATES_JSON)

        _run_command(tenant=self.tenant.slug)

        config.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual(config.credentials["tax_rates"], EXPECTED_SALES_MAP)
        self.assertEqual(other.credentials["tax_rates"], {"9.0": "old"})

    @patch(_PATCH_TARGET)
    def test_skips_inactive_and_other_provider(self, mock_req: MagicMock) -> None:
        config = _make_moneybird_config(self.tenant, OLD_BAD_MAP, is_active=False)
        snelstart = AccountingConfig.objects.create(
            tenant=self.other_tenant,
            provider="snelstart",
            is_active=True,
            credentials={"tax_rates_cache": []},
        )
        mock_req.return_value = _mock_tax_response(payload=TAX_RATES_JSON)

        _run_command()

        # Geen active Moneybird-config -> geen API-call, mappings ongemoeid.
        mock_req.assert_not_called()
        config.refresh_from_db()
        snelstart.refresh_from_db()
        self.assertEqual(config.credentials["tax_rates"], OLD_BAD_MAP)
        self.assertEqual(snelstart.credentials, {"tax_rates_cache": []})
